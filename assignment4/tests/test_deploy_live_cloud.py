"""Tests of the gcloud side of the live checks (deploy/cloud/live*.py, deploy/db_report.py), offline.

Standard library only. Every gcloud command goes to a scripted fake runner and every Google API call to a
fake HTTP client; both are test doubles, never evidence of a live run. The project id, its number, the
service URLs and every identifier below are synthetic. The live checks themselves stay live checks of
M3: their evidence is the result file that each subcommand writes against the deployed project (ADR 0040,
item 5), never these tests.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import db_report  # noqa: E402
from deploy.cloud import commands, live, live_grants, live_iam, live_inventory, names  # noqa: E402
from deploy.cloud.live_record import Live, LiveCheckError, leaks, parse_time, result, write_result  # noqa: E402
from deploy.cloud.records import CredentialShapeError  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402

PROJECT = "example-proj-123"
NUMBER = "123456789012"
DIGESTS = {image: "sha256:" + (f"{index:x}" * 64)[:64] for index, image in enumerate(names.IMAGES, start=10)}
SENTINEL_TOKEN = "ya29.sentinel-access-token-value-0001"
REGISTRY = f"us-central1-docker.pkg.dev/{PROJECT}/csci599-a4"


def url_of(image: str) -> str:
    return f"https://csci599-a4-{image}-x7y8z9-uc.a.run.app"


def email(account: str) -> str:
    return names.service_account_email(account, PROJECT)


Answer = str | Outcome | Callable[[Sequence[str]], Outcome]


class FakeGcloud:
    """A scripted test double for the runner: the first rule whose words all occur in the command answers."""

    def __init__(self, rules: Sequence[tuple[str, Answer]]) -> None:
        self.rules = list(rules)
        self.calls: list[tuple[str, ...]] = []

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        command = tuple(argv)
        self.calls.append(command)
        joined = " ".join(command)
        for words, answer in self.rules:
            if all(word in joined for word in words.split("|")):
                if callable(answer):
                    return answer(command)
                return answer if isinstance(answer, Outcome) else Outcome(0, answer, "")
        return Outcome(1, "", f"ERROR: (gcloud) no fake answer for: {joined}")


def services_json(*, digests: Mapping[str, str] = DIGESTS, labels: Mapping[str, str] | None = None) -> str:
    rows = []
    for number, service in enumerate(names.SERVICES):
        image = names.IMAGE_OF_SERVICE[service]
        rows.append(
            {
                "metadata": {
                    "name": service,
                    "labels": dict(labels if labels is not None else names.LABELS),
                    "creationTimestamp": f"2026-11-25T06:4{number}:00.123456Z",
                },
                "spec": {
                    "template": {
                        "spec": {
                            "serviceAccountName": email(service),
                            "timeoutSeconds": 300,
                            "containers": [
                                {
                                    "image": f"{REGISTRY}/{image}@{digests[image]}",
                                    "env": [
                                        {"name": "A4_DB_USER"},
                                        {
                                            "name": "A4_DB_PASSWORD",
                                            "valueFrom": {
                                                "secretKeyRef": {
                                                    "name": names.SECRET_DB[commands.SERVICE_SPECS[service].db_role]
                                                }
                                            },
                                        },
                                    ],
                                }
                            ],
                        }
                    }
                },
                "status": {"latestReadyRevisionName": f"{service}-00002-abc"},
            }
        )
    return json.dumps(rows)


def jobs_json() -> str:
    return json.dumps(
        [
            {
                "metadata": {
                    "name": names.MIGRATE,
                    "labels": dict(names.LABELS),
                    "creationTimestamp": "2026-11-25T06:38:40Z",
                },
                "spec": {
                    "template": {
                        "spec": {
                            "template": {
                                "spec": {
                                    "serviceAccountName": email(names.MIGRATE),
                                    "containers": [{"image": f"{REGISTRY}/migrate@{DIGESTS['migrate']}"}],
                                }
                            }
                        }
                    }
                },
            }
        ]
    )


def scheduler_json() -> str:
    rows = []
    for job, target in names.TICK_TARGET.items():
        url = url_of(names.IMAGE_OF_SERVICE[target])
        rows.append(
            {
                "name": f"projects/{PROJECT}/locations/us-central1/jobs/{job}",
                "schedule": names.TICK_SCHEDULE,
                "timeZone": names.TICK_TIME_ZONE,
                "state": "ENABLED",
                "httpTarget": {
                    "uri": f"{url}{names.TICK_PATH}",
                    "httpMethod": "POST",
                    "oidcToken": {"serviceAccountEmail": email(names.SCHED), "audience": url},
                },
            }
        )
    return json.dumps(rows)


def audit_json() -> str:
    entries = [
        {
            "timestamp": f"2026-11-25T05:50:2{index}.000000123Z",
            "protoPayload": {"methodName": live_inventory.CREATE_ACCOUNT, "response": {"email": email(account)}},
        }
        for index, account in enumerate(names.SERVICE_ACCOUNTS)
    ]
    # An earlier incarnation of csci599-a4-desk, a deleted spike account and Google's account: none counts.
    entries.append(
        {
            "timestamp": "2026-11-21T03:43:00Z",
            "protoPayload": {"methodName": live_inventory.CREATE_ACCOUNT, "response": {"email": email(names.DESK)}},
        }
    )
    entries.append(
        {
            "timestamp": "2026-11-21T03:43:07Z",
            "protoPayload": {
                "methodName": live_inventory.CREATE_ACCOUNT,
                "response": {"email": email("csci599-a4-spike-desk")},
            },
        }
    )
    entries.append(
        {
            "timestamp": "2026-11-20T23:09:24Z",
            "protoPayload": {
                "methodName": live_inventory.CREATE_ACCOUNT,
                "response": {"email": f"{NUMBER}-compute@developer.gserviceaccount.com"},
            },
        }
    )
    for job in names.SCHEDULER_JOBS:
        for second in ("15", "21"):
            entries.append(
                {
                    "timestamp": f"2026-11-25T06:42:{second}Z",
                    "protoPayload": {
                        "methodName": live_inventory.CREATE_SCHEDULER_JOB,
                        "response": {"name": f"projects/{PROJECT}/locations/us-central1/jobs/{job}"},
                    },
                }
            )
    return json.dumps(entries)


def inventory_rules(**overrides: Answer) -> list[tuple[str, Answer]]:
    secrets = [
        {
            "name": f"projects/{NUMBER}/secrets/{secret}",
            "labels": dict(names.LABELS),
            "createTime": "2026-11-25T06:27:14Z",
        }
        for secret in names.ALL_SECRETS
    ]
    rules: dict[str, Answer] = {
        "projects|describe|projectNumber": NUMBER,
        "services|describe|csci599-a4-desk|status.url": url_of("desk"),
        "services|describe|csci599-a4-gate|status.url": url_of("gate"),
        "services|describe|csci599-a4-counterparty|status.url": url_of("counterparty"),
        "run|services|list": services_json(),
        "run|jobs|list": jobs_json(),
        "scheduler|jobs|list": scheduler_json(),
        "sql|instances|list": json.dumps(
            [
                {
                    "name": names.SQL_INSTANCE,
                    "settings": {"userLabels": dict(names.LABELS), "tier": "db-f1-micro"},
                    "createTime": "2026-11-25T06:28:02.219Z",
                }
            ]
        ),
        "secrets|list": json.dumps(secrets),
        "repositories|list": json.dumps(
            [
                {
                    "name": f"projects/{PROJECT}/locations/us-central1/repositories/csci599-a4",
                    "labels": dict(names.LABELS),
                    "createTime": "2026-11-25T05:50:33Z",
                }
            ]
        ),
        "docker|images|list": json.dumps(
            [
                {
                    "package": f"us-central1-docker.pkg.dev/{PROJECT}/csci599-a4/{image}",
                    "version": digest,
                    "tags": ["build-0123456789ab"],
                    "createTime": "2026-11-25T06:23:26Z",
                }
                for image, digest in DIGESTS.items()
            ]
        ),
        "service-accounts|list": json.dumps(
            [{"email": email(account), "disabled": False} for account in names.SERVICE_ACCOUNTS]
            + [{"email": f"{NUMBER}-compute@developer.gserviceaccount.com", "disabled": False}]
        ),
        "storage|buckets|list": json.dumps(
            [
                {"name": f"{PROJECT}_cloudbuild", "creation_time": "2026-11-25T06:22:08+0000"},
                {"name": f"{NUMBER}-us-central1-cloudbuild-logs", "creation_time": "2026-11-25T06:22:10+0000"},
            ]
        ),
        "logging|read|cloudaudit": audit_json(),
        # No uptime check or alert policy before the owner creates them (deploy/cloud/monitoring.py).
        "monitoring|uptime|list-configs": "[]",
        "monitoring|policies|list": "[]",
    }
    rules.update(overrides)
    return list(rules.items())


def deploy_record(directory: Path, digests: Mapping[str, str] = DIGESTS) -> Path:
    path = directory / "deploy-record.json"
    path.write_text(
        json.dumps(
            {
                "build_id": "build-0123456789ab",
                "billing_window_start_utc": "2026-11-25T06:21:51Z",
                "images": dict(digests),
                "image_references": {
                    image: f"us-central1-docker.pkg.dev/<project>/csci599-a4/{image}@{digest}"
                    for image, digest in digests.items()
                },
            }
        ),
        encoding="ascii",
    )
    return path


def by_id(record: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {criterion["id"]: criterion for criterion in record["criteria"]}


class ResultWriterTests(unittest.TestCase):
    """The result record and its writer, shared by every live check.

    Checks: T-DEP-13, T-SAFE-18, T-GATE-35, T-GATE-40, T-SAFE-22, T-GATE-33, T-DEP-03
    """

    def live(self) -> Live:
        return Live(PROJECT, FakeGcloud([]), number=NUMBER, urls={"desk": url_of("desk")})

    def test_the_writer_redacts_the_project_the_number_and_every_run_app_address(self) -> None:
        record = result(
            "T-DEP-13",
            "inventory",
            [],
            note=f"{PROJECT} {NUMBER} {url_of('desk')}/health https://other-service-{NUMBER}.us-central1.run.app",
        )
        with tempfile.TemporaryDirectory() as directory:
            text = write_result(Path(directory) / "result.json", record, self.live())
        self.assertEqual(leaks(text, PROJECT, NUMBER), [])
        self.assertIn("<desk-url>/health", text)
        self.assertTrue(text.isascii())

    def test_the_writer_refuses_a_credential_shape_and_never_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "result.json"
            with self.assertRaises(CredentialShapeError):
                write_result(path, result("T-SAFE-18", "iam", [], note=SENTINEL_TOKEN), self.live())
            self.assertFalse(path.exists())
            write_result(path, result("T-SAFE-18", "iam", []), self.live())
            with self.assertRaises(FileExistsError):
                write_result(path, result("T-SAFE-18", "iam", []), self.live())

    def test_a_result_passes_only_when_every_criterion_passed(self) -> None:
        from deploy.cloud.live_record import Criterion

        passed = result("T-DEP-13", "inventory", [Criterion("a", "a", True)])
        unmeasured = result("T-DEP-13", "inventory", [Criterion("a", "a", True), Criterion("b", "b", None)])
        self.assertTrue(passed["passed"] and passed["complete"])
        self.assertFalse(unmeasured["passed"])
        self.assertFalse(unmeasured["complete"])
        self.assertFalse(result("T-DEP-13", "inventory", [])["passed"])

    def test_times_of_every_gcloud_form_parse_to_utc(self) -> None:
        for text in ("2026-11-25T06:22:10+0000", "2026-11-25T06:22:10.000000123Z", "2026-11-25T06:22:10Z"):
            parsed = parse_time(text)
            self.assertIsNotNone(parsed, text)
            assert parsed is not None
            self.assertEqual(parsed.strftime("%Y-%m-%dT%H:%M:%S"), "2026-11-25T06:22:10")
        self.assertIsNone(parse_time("yesterday"))

    def test_a_leak_left_after_redaction_stops_the_write(self) -> None:
        unknown = Live(PROJECT, FakeGcloud([]), number=None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "result.json"
            with (
                mock.patch("deploy.cloud.live_record.render", return_value=f"{PROJECT}\n"),
                self.assertRaises(LiveCheckError),
            ):
                write_result(path, result("T-DEP-13", "inventory", []), unknown)
            self.assertFalse(path.exists())


class InventoryTests(unittest.TestCase):
    """The inventory of the deployed project against deploy/ and the deploy record.

    Checks: T-DEP-13
    """

    def run_inventory(
        self, rules: list[tuple[str, Answer]], digests: Mapping[str, str] = DIGESTS
    ) -> tuple[dict[str, Any], FakeGcloud]:
        runner = FakeGcloud(rules)
        with tempfile.TemporaryDirectory() as directory:
            record = live_inventory.run(Live(PROJECT, runner), deploy_record(Path(directory), digests))
        return record, runner

    def test_the_deployed_skeleton_passes_every_criterion(self) -> None:
        record, _ = self.run_inventory(inventory_rules())
        criteria = by_id(record)
        self.assertTrue(record["passed"], {key: value["passed"] for key, value in criteria.items()})
        self.assertEqual(
            set(criteria),
            {
                "services",
                "sql_instance",
                "secrets",
                "scheduler_jobs",
                "named_and_labelled",
                "nothing_undefined",
                "digests",
                "billing_window_start",
            },
        )
        # The earliest creation of a present, deployed resource; not the deleted spike account, not an earlier
        # incarnation of csci599-a4-desk and not Google's own account.
        self.assertEqual(record["billing_window_start"], "2026-11-25T05:50:20.000000Z")
        self.assertEqual(
            criteria["billing_window_start"]["measured"]["first_resource"], "service account csci599-a4-desk"
        )
        times = criteria["billing_window_start"]["measured"]["creation_times"]
        self.assertEqual(times["scheduler job csci599-a4-tick-desk"], "2026-11-25T06:42:15.000000Z")
        self.assertNotIn("service account csci599-a4-spike-desk", times)
        deviation = criteria["named_and_labelled"]["measured"]["accepted_deviation"]
        self.assertEqual(len(deviation["buckets"]), 2)

    def test_every_read_is_a_value_free_listing(self) -> None:
        _, runner = self.run_inventory(inventory_rules())
        for command in runner.calls:
            joined = " ".join(command)
            self.assertNotIn("versions access", joined)
            self.assertNotIn("print-access-token", joined)
            self.assertTrue(any(word in joined for word in ("list", "describe", "logging read")), joined)
            self.assertNotIn(" create ", f" {joined} ")
            self.assertNotIn(" delete ", f" {joined} ")

    def test_a_resource_that_deploy_does_not_define_fails_the_check(self) -> None:
        secrets = [
            {"name": f"projects/{NUMBER}/secrets/{secret}", "labels": dict(names.LABELS)}
            for secret in names.ALL_SECRETS
        ]
        secrets.append({"name": f"projects/{NUMBER}/secrets/stray-secret", "labels": {}})
        buckets = json.dumps([{"name": f"{PROJECT}_cloudbuild"}, {"name": "someone-elses-bucket"}])
        record, _ = self.run_inventory(
            inventory_rules(**{"secrets|list": json.dumps(secrets), "storage|buckets|list": buckets})
        )
        criteria = by_id(record)
        self.assertFalse(criteria["nothing_undefined"]["passed"])
        self.assertIn("secret stray-secret", criteria["nothing_undefined"]["measured"]["not_defined"])
        self.assertIn("bucket someone-elses-bucket", criteria["nothing_undefined"]["measured"]["not_defined"])
        self.assertFalse(criteria["named_and_labelled"]["passed"])
        self.assertFalse(record["passed"])

    def test_a_missing_label_fails_the_naming_criterion(self) -> None:
        record, _ = self.run_inventory(inventory_rules(**{"run|services|list": services_json(labels={})}))
        criteria = by_id(record)
        self.assertFalse(criteria["named_and_labelled"]["passed"])
        self.assertIn("Cloud Run service csci599-a4-desk", criteria["named_and_labelled"]["measured"]["not_labelled"])

    def test_a_digest_other_than_the_record_fails(self) -> None:
        changed = dict(DIGESTS, desk="sha256:" + "f" * 64)
        record, _ = self.run_inventory(inventory_rules(**{"run|services|list": services_json(digests=changed)}))
        criteria = by_id(record)
        self.assertFalse(criteria["digests"]["passed"])
        self.assertEqual(criteria["digests"]["measured"]["images"]["desk"]["running"], "sha256:" + "f" * 64)

    def test_a_failed_listing_leaves_its_criteria_unmeasured(self) -> None:
        record, _ = self.run_inventory(
            inventory_rules(
                **{"sql|instances|list": Outcome(1, "", "ERROR: (gcloud.sql.instances.list) PERMISSION_DENIED")}
            )
        )
        criteria = by_id(record)
        self.assertIsNone(criteria["sql_instance"]["passed"])
        self.assertIsNone(criteria["nothing_undefined"]["passed"])
        self.assertFalse(record["complete"])
        self.assertFalse(record["passed"])

    def test_two_services_on_one_account_fail_the_services_criterion(self) -> None:
        rows = json.loads(services_json())
        rows[1]["spec"]["template"]["spec"]["serviceAccountName"] = email(names.DESK)
        record, _ = self.run_inventory(inventory_rules(**{"run|services|list": json.dumps(rows)}))
        self.assertFalse(by_id(record)["services"]["passed"])


def policy(*bindings: tuple[str, Sequence[str]]) -> str:
    return json.dumps({"bindings": [{"role": role, "members": list(members)} for role, members in bindings]})


def iam_rules(
    *,
    secret_policies: Mapping[str, str] | None = None,
    project_policy: str | None = None,
    account_policies: Mapping[str, str] | None = None,
    users: str | None = None,
) -> list[tuple[str, Answer]]:
    readers: dict[str, list[str]] = {}
    for secret, account in commands.SECRET_READERS:
        readers.setdefault(secret, []).append(f"serviceAccount:{email(account)}")
    secrets = {
        secret: policy(("roles/secretmanager.secretAccessor", readers.get(secret, []))) for secret in names.ALL_SECRETS
    }
    secrets.update(secret_policies or {})
    rules: list[tuple[str, Answer]] = [("projects|describe|projectNumber", NUMBER)]
    rules += [(f"secrets|get-iam-policy|{secret} ", text) for secret, text in secrets.items()]
    rules += [
        (f"service-accounts|get-iam-policy|{email(account)}", (account_policies or {}).get(account, '{"etag": "ACAB"}'))
        for account in names.SERVICE_ACCOUNTS
    ]
    rules += [
        (
            "projects|get-iam-policy",
            project_policy
            or policy(
                (
                    "roles/cloudsql.client",
                    [f"serviceAccount:{email(a)}" for a in (names.DESK, names.GATE, names.COUNTERPARTY, names.MIGRATE)],
                ),
                ("roles/owner", ["user:someone@example.com"]),
            ),
        ),
        ("sql|users|list", users or json.dumps([{"name": role} for role in (*names.DATABASE_ROLES, names.ROLE_ADMIN)])),
        ("run|services|list", services_json()),
        ("print-access-token|--impersonate-service-account", SENTINEL_TOKEN),
        ("auth|print-access-token", SENTINEL_TOKEN),
    ]
    return rules


class FakeHttp:
    """A test double for the Google APIs' testIamPermissions: answers by URL with the permissions given."""

    def __init__(self, grant: Callable[[str, list[str]], list[str]]) -> None:
        self.grant = grant
        self.calls: list[tuple[str, str]] = []

    def request(
        self, method: str, url: str, headers: Mapping[str, str], body: Mapping[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        self.calls.append((method, url))
        asked = list((body or {}).get("permissions", []))
        return 200, {"permissions": self.grant(url, asked)}


def secret_suffix(secret: str) -> str:
    return f"/secrets/{secret}:testIamPermissions"


class IamTests(unittest.TestCase):
    """What desk and counterparty can reach on the deployed project.

    Checks: T-SAFE-18
    """

    def run_iam(self, rules: list[tuple[str, Answer]], http: FakeHttp, *, impersonate: bool = True) -> dict[str, Any]:
        return live_iam.run(Live(PROJECT, FakeGcloud(rules)), http=http, impersonate=impersonate)

    def test_the_designed_policies_pass_and_testing_as_the_accounts_needs_the_token_creator_role(self) -> None:
        http = FakeHttp(lambda url, asked: [])
        record = self.run_iam(iam_rules(), http)
        criteria = by_id(record)
        for key in ("no_foreign_secret", "no_project_secret_role", "cannot_impersonate_gate", "no_other_database_user"):
            self.assertTrue(criteria[key]["passed"], key)
        self.assertIsNone(criteria["tested_as_accounts"]["passed"])
        self.assertIn("roles/iam.serviceAccountTokenCreator", criteria["tested_as_accounts"]["note"])
        self.assertFalse(record["passed"])
        # Only the caller's own permission was asked: no call ran as an account.
        self.assertTrue(all("serviceAccounts/" in url for _, url in http.calls))
        self.assertEqual(len(http.calls), 2)

    def test_a_binding_on_another_roles_secret_fails(self) -> None:
        desk = f"serviceAccount:{email(names.DESK)}"
        record = self.run_iam(
            iam_rules(
                secret_policies={
                    names.SECRET_DB[names.ROLE_GATE]: policy(("roles/secretmanager.secretAccessor", [desk]))
                }
            ),
            FakeHttp(lambda url, asked: []),
        )
        criteria = by_id(record)
        self.assertFalse(criteria["no_foreign_secret"]["passed"])
        self.assertEqual(criteria["no_foreign_secret"]["measured"][names.DESK], [names.SECRET_DB[names.ROLE_GATE]])
        self.assertEqual(criteria["no_foreign_secret"]["measured"][names.COUNTERPARTY], [])

    def test_a_project_level_editor_role_fails_three_criteria(self) -> None:
        counterparty = f"serviceAccount:{email(names.COUNTERPARTY)}"
        record = self.run_iam(
            iam_rules(project_policy=policy(("roles/editor", [counterparty]))), FakeHttp(lambda url, asked: [])
        )
        criteria = by_id(record)
        self.assertFalse(criteria["no_project_secret_role"]["passed"])
        self.assertFalse(criteria["cannot_impersonate_gate"]["passed"])
        self.assertFalse(criteria["no_foreign_secret"]["passed"])
        self.assertFalse(criteria["no_other_database_user"]["passed"])

    def test_a_token_creator_binding_on_gate_fails(self) -> None:
        desk = f"serviceAccount:{email(names.DESK)}"
        record = self.run_iam(
            iam_rules(account_policies={names.GATE: policy(("roles/iam.serviceAccountTokenCreator", [desk]))}),
            FakeHttp(lambda url, asked: []),
        )
        self.assertFalse(by_id(record)["cannot_impersonate_gate"]["passed"])

    def test_an_iam_database_user_for_desk_fails(self) -> None:
        users = json.dumps(
            [
                {"name": "desk_rw"},
                {"name": email(names.DESK).removesuffix(".gserviceaccount.com"), "type": "CLOUD_IAM_SERVICE_ACCOUNT"},
            ]
        )
        record = self.run_iam(iam_rules(users=users), FakeHttp(lambda url, asked: []))
        self.assertFalse(by_id(record)["no_other_database_user"]["passed"])

    def test_tests_as_the_accounts_run_when_allowed_and_find_a_forbidden_permission(self) -> None:
        forbidden = names.SECRET_DB[names.ROLE_MIGRATOR]

        def grant(url: str, asked: list[str]) -> list[str]:
            if url.endswith(":testIamPermissions") and asked == ["iam.serviceAccounts.getAccessToken"]:
                return asked  # the caller may mint both accounts' tokens
            if url.endswith(secret_suffix(forbidden)):
                return ["secretmanager.versions.access"]
            return []

        http = FakeHttp(grant)
        record = self.run_iam(iam_rules(), http)
        criteria = by_id(record)
        self.assertTrue(criteria["tested_as_accounts"]["passed"])
        self.assertFalse(criteria["no_foreign_secret"]["passed"])
        self.assertIn(forbidden, criteria["no_foreign_secret"]["measured"][names.DESK])
        with tempfile.TemporaryDirectory() as directory:
            text = write_result(Path(directory) / "iam.json", record, Live(PROJECT, FakeGcloud([]), number=NUMBER))
        self.assertNotIn(SENTINEL_TOKEN, text)
        self.assertEqual(leaks(text, PROJECT, NUMBER), [])

    def test_no_impersonation_reads_policies_only(self) -> None:
        http = FakeHttp(lambda url, asked: asked)
        runner = FakeGcloud(iam_rules())
        record = live_iam.run(Live(PROJECT, runner), http=http, impersonate=False)
        self.assertEqual(http.calls, [])
        self.assertFalse(any("print-access-token" in " ".join(command) for command in runner.calls))
        self.assertIsNone(by_id(record)["tested_as_accounts"]["passed"])

    def test_the_forbidden_secrets_are_the_three_kinds_of_the_pass_condition(self) -> None:
        desk = live_iam.forbidden_secrets(names.DESK)
        self.assertNotIn(names.SECRET_DB[names.ROLE_DESK], desk)
        self.assertIn(names.SECRET_DB[names.ROLE_MIGRATOR], desk)
        self.assertIn(names.SECRET_DB[names.ROLE_ADMIN], desk)
        self.assertIn(names.SECRET_SESSION[names.GATE], desk)
        self.assertIn(names.SECRET_DB[names.ROLE_DESK], live_iam.forbidden_secrets(names.COUNTERPARTY))


def probe(role: str, action: str, sqlstate: str | None = "42501", passed: bool = True, **extra: Any) -> dict[str, Any]:
    return {
        "role": role,
        "action": action,
        "sqlstate": sqlstate,
        "passed": passed,
        "rows_before": 0,
        "rows_after": 0,
        **extra,
    }


def role_facts(*, accepted_other: bool = False) -> dict[str, Any]:
    return {
        "schema_create": [],
        "attributes": dict.fromkeys(live_grants.ATTRIBUTES, False) | {"rolcanlogin": True},
        "memberships": [],
        "databases": [
            {
                "database": "cloudsqladmin",
                "application_database": False,
                "connect": True,
                "create": False,
                "temporary": True,
                "attempted": True,
                "accepted": accepted_other,
                "sqlstate": None if accepted_other else "28000",
            },
            {
                "database": names.DATABASE,
                "application_database": True,
                "connect": True,
                "create": False,
                "temporary": False,
                "attempted": True,
                "accepted": True,
                "sqlstate": None,
            },
            {
                "database": "template0",
                "application_database": False,
                "connect": False,
                "create": False,
                "temporary": False,
                "attempted": False,
                "accepted": None,
                "sqlstate": None,
            },
        ],
    }


def grants_report(**changes: Any) -> dict[str, Any]:
    probes = []
    for role in live_grants.DDL_ROLES:
        probes += [probe(role, f"CREATE TABLE in {schema}") for schema in ("public", "erp", "cases")]
        probes += [probe(role, "CREATE SCHEMA"), probe(role, "CREATE TEMP TABLE")]
    probes += [
        probe("desk_rw", f"{action} {table}") for table in live_grants.MONEY_TABLES for action in live_grants.WRITES
    ]
    probes.append(probe("gate_rw", "INSERT erp.payments", None, returned="gate_rw"))
    report: dict[str, Any] = {
        "record": live_grants.REPORT_RECORD,
        "ok": True,
        "mode": "grants",
        "comparison": {
            "differences": 0,
            "roles": {
                role: {"extra": [], "missing": [], "membership_differences": []} for role in live_grants.COMPARED_ROLES
            },
        },
        "roles": {role: role_facts() for role in live_grants.DDL_ROLES},
        "probes": {"failed": 0, "passed": True, "total": 200, "kept": probes},
    }
    report.update(changes)
    return report


def desk_probe(outcome: str = "refused", sqlstate: str | None = "42501") -> dict[str, Any]:
    return {
        "record": live_grants.PROBE_RECORD,
        "problems": [],
        "probe": {
            "role": "desk_rw",
            "ended_in": "ROLLBACK",
            "statements": [{"table": "erp.payments", "outcome": outcome, "sqlstate": sqlstate}],
        },
    }


class GrantsTests(unittest.TestCase):
    """The command plan of the deployed grants check and its judge.

    Checks: T-GATE-35
    """

    def test_the_grants_report_is_an_execution_of_the_existing_migration_job(self) -> None:
        argv = live_grants.grants_execution(PROJECT)
        self.assertEqual(argv[:5], ("gcloud", "run", "jobs", "execute", names.MIGRATE))
        self.assertIn("--args=python,-m,deploy.db_report,grants", argv)
        self.assertIn("--wait", argv)

    def test_the_probe_job_runs_as_the_desk_identity_with_only_its_database_secret(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            record = json.loads(deploy_record(Path(directory)).read_text(encoding="ascii"))
        argv = live_grants.create_probe_job(PROJECT, live_grants.desk_image(PROJECT, record))
        joined = " ".join(argv)
        self.assertIn(f"--service-account={email(names.DESK)}", argv)
        self.assertIn(f"--set-secrets=A4_DB_PASSWORD={names.SECRET_DB[names.ROLE_DESK]}:latest", argv)
        self.assertEqual(joined.count("--set-secrets"), 1)
        self.assertIn(f"/csci599-a4/desk@{DIGESTS['desk']}", joined)
        self.assertNotIn("<project>", joined)
        self.assertIn(f"--labels={names.labels_flag()}", argv)
        script = next(item for item in argv if item.startswith("--args="))
        self.assertTrue(script.startswith("--args=^|^python|-c|"))
        self.assertEqual(script.count("|"), 3)
        compile(script.split("|", 3)[3], "<probe>", "exec")

    def test_the_plan_runs_nothing_and_names_the_missing_staging(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lines = live_grants.plan_lines(PROJECT, deploy_record(Path(directory)))
        self.assertTrue(any("db/catalog.py" in line and "build_context" in line for line in lines))
        self.assertTrue(any(line.startswith("gcloud run jobs delete csci599-a4-probe-desk") for line in lines))

    def test_a_clean_report_and_a_refused_insert_pass_every_criterion(self) -> None:
        criteria, context = live_grants.judge(grants_report(), desk_probe())
        self.assertTrue(all(criterion.passed for criterion in criteria), [(c.id, c.passed) for c in criteria])
        self.assertTrue(context["gate_payment_insert"]["passed"])

    def test_an_extra_write_on_payments_fails_two_criteria(self) -> None:
        report = grants_report()
        report["comparison"]["roles"]["desk_rw"]["extra"] = [
            {"object": "TABLE erp.payments", "privilege": "INSERT", "column": None}
        ]
        criteria = {c.id: c for c in live_grants.judge(report, desk_probe())[0]}
        self.assertFalse(criteria["grants_equal_generated_file"].passed)
        self.assertFalse(criteria["desk_no_money_writes"].passed)

    def test_a_ddl_right_on_a_database_that_accepts_the_role_fails(self) -> None:
        report = grants_report()
        report["roles"]["vendor_rw"] = role_facts(accepted_other=True)
        criteria = {c.id: c for c in live_grants.judge(report, desk_probe())[0]}
        self.assertFalse(criteria["no_ddl_right"].passed)
        self.assertTrue(criteria["no_ddl_right"].measured["desk_rw"]["passed"])

    def test_a_ddl_attempt_that_is_not_refused_with_42501_fails(self) -> None:
        report = grants_report()
        report["probes"]["kept"][0] = probe("desk_rw", "CREATE TABLE in public", "42P07", passed=False)
        criteria = {c.id: c for c in live_grants.judge(report, desk_probe())[0]}
        self.assertFalse(criteria["no_ddl_right"].passed)

    def test_an_accepted_insert_by_the_desk_job_fails(self) -> None:
        criteria = {c.id: c for c in live_grants.judge(grants_report(), desk_probe("accepted, rolled back", None))[0]}
        self.assertFalse(criteria["desk_job_insert_refused"].passed)

    def test_missing_lines_leave_the_criteria_unmeasured(self) -> None:
        criteria = live_grants.judge(None, None)[0]
        self.assertTrue(all(criterion.passed is None for criterion in criteria))
        failed = live_grants.judge({"record": live_grants.REPORT_RECORD, "ok": False, "error": "SQLSTATE 28P01"}, None)
        self.assertEqual(failed[1]["report_error"], "SQLSTATE 28P01")

    def test_the_lines_are_found_in_json_or_text_payloads(self) -> None:
        line = grants_report()
        entries = [{"textPayload": "starting"}, {"textPayload": json.dumps(line)}]
        self.assertEqual(live_grants.find_record(entries, live_grants.REPORT_RECORD), line)
        self.assertEqual(live_grants.find_record([{"jsonPayload": line}], live_grants.REPORT_RECORD), line)
        self.assertIsNone(live_grants.find_record([{"jsonPayload": {"record": "other"}}], live_grants.REPORT_RECORD))

    def test_the_judge_reads_both_executions_from_the_logs(self) -> None:
        rules: list[tuple[str, Answer]] = [
            ("projects|describe|projectNumber", NUMBER),
            (f'logging|read|job_name="{names.MIGRATE}"', json.dumps([{"jsonPayload": grants_report()}])),
            (
                f'logging|read|job_name="{live_grants.PROBE_JOB}"',
                json.dumps([{"textPayload": json.dumps(desk_probe())}]),
            ),
        ]
        record = live_grants.run(
            Live(PROJECT, FakeGcloud(rules)), grants_execution_name="m-1", probe_execution_name="p-1"
        )
        self.assertTrue(record["passed"], record["criteria"])


class FakeConnection:
    """A test double for a psycopg connection that answers the reporter's catalog queries."""

    def __init__(self, answers: Mapping[str, list[tuple[Any, ...]]]) -> None:
        self.answers = answers

    def execute(self, query: str, parameters: Any = None) -> FakeConnection._Cursor:
        for marker, rows in self.answers.items():
            if marker in query:
                return FakeConnection._Cursor(rows)
        raise AssertionError(f"unexpected query: {query}")

    class _Cursor:
        def __init__(self, rows: list[tuple[Any, ...]]) -> None:
            self.rows = rows

        def __iter__(self) -> Any:
            return iter(self.rows)

        def fetchone(self) -> tuple[Any, ...] | None:
            return self.rows[0] if self.rows else None


class DbReportTests(unittest.TestCase):
    """The read-only reporter that the migration job runs for the deployed grants.

    Checks: T-GATE-35
    """

    def test_a_refusal_named_only_in_the_connection_message_gets_its_sqlstate(self) -> None:
        rejected = (
            'connection failed: FATAL:  pg_hba.conf rejects connection for host "[local]", '
            'user "desk_rw", database "cloudsqladmin", no encryption'
        )
        self.assertEqual(db_report.server_refusal(rejected), "28000")
        self.assertEqual(db_report.server_refusal("FATAL:  password authentication failed for user"), "28P01")
        self.assertEqual(db_report.server_refusal("FATAL:  permission denied for database x"), "42501")
        self.assertIsNone(db_report.server_refusal("connection timeout expired"))
        self.assertTrue(live_grants.refused_by_rule(db_report.server_refusal(rejected)))

    def test_a_role_is_measured_with_an_attempt_on_every_database_it_may_connect_to(self) -> None:
        connection = FakeConnection(
            {
                "has_schema_privilege": [("public", False), ("erp", False)],
                "FROM pg_catalog.pg_roles WHERE": [(False, False, False, False, False, True)],
                "pg_auth_members": [],
                "has_database_privilege": [
                    ("cloudsqladmin", True, False, True),
                    ("countersign", True, False, False),
                    ("template0", False, False, False),
                ],
            }
        )
        attempts: list[tuple[str, str]] = []

        def attempt(role: str, database: str) -> str | None:
            attempts.append((role, database))
            return "28000" if database == "cloudsqladmin" else None

        facts = db_report.measure_role(connection, "desk_rw", "countersign", attempt)
        self.assertEqual(attempts, [("desk_rw", "cloudsqladmin"), ("desk_rw", "countersign")])
        self.assertEqual(facts["schema_create"], [])
        report = grants_report(roles={"desk_rw": facts, "vendor_rw": facts})
        criteria = {c.id: c for c in live_grants.judge(report, desk_probe())[0]}
        self.assertTrue(criteria["no_ddl_right"].passed, criteria["no_ddl_right"].measured)

    def test_the_refusal_rule_of_adr_0037(self) -> None:
        self.assertTrue(db_report.refused_by_rule("28000"))
        self.assertTrue(db_report.refused_by_rule("28P01"))
        self.assertTrue(db_report.refused_by_rule("42501"))
        self.assertFalse(db_report.refused_by_rule("57P03"))
        self.assertFalse(db_report.refused_by_rule(None))

    def test_only_the_needed_and_the_failed_probes_are_printed(self) -> None:
        self.assertTrue(db_report.kept_probe(probe("desk_rw", "CREATE SCHEMA")))
        self.assertTrue(db_report.kept_probe(probe("gate_rw", "INSERT erp.payments", None)))
        self.assertFalse(db_report.kept_probe(probe("eval_ro", "INSERT erp.payments")))
        self.assertTrue(db_report.kept_probe(probe("eval_ro", "DELETE erp.payments", None, passed=False)))

    def test_without_its_settings_the_report_names_the_problems_and_no_value(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = db_report.main(
                ["grants"], env={"A4_DB_INSTANCE": f"{PROJECT}:us-central1:x", "A4_DB_ADMIN_PASSWORD": "short"}
            )
        self.assertEqual(status, 2)
        line = json.loads(output.getvalue())
        self.assertEqual(line["record"], db_report.RECORD)
        self.assertFalse(line["ok"])
        self.assertNotIn("short", output.getvalue())


class CommandLineTests(unittest.TestCase):
    """The subcommands of python -m deploy.cloud.live that need no password.

    Checks: T-DEP-13, T-GATE-35
    """

    def test_inventory_writes_a_new_redacted_file_and_refuses_an_existing_one(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "inventory.json"
            record = deploy_record(Path(directory))
            with contextlib.redirect_stdout(io.StringIO()):
                status = live.main(
                    ["inventory", "--project", PROJECT, "--out", str(out), "--record", str(record)],
                    runner=FakeGcloud(inventory_rules()),
                )
            self.assertEqual(status, 0)
            text = out.read_text(encoding="ascii")
            self.assertEqual(leaks(text, PROJECT, NUMBER), [])
            self.assertEqual(json.loads(text)["check"], "T-DEP-13")
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                live.main(["inventory", "--project", PROJECT, "--out", str(out)], runner=FakeGcloud(inventory_rules()))

    def test_grants_plan_prints_commands_and_runs_none(self) -> None:
        runner = FakeGcloud([])
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(output):
            status = live.main(
                ["grants", "--project", PROJECT, "--plan", "--record", str(deploy_record(Path(directory)))],
                runner=runner,
            )
        self.assertEqual(status, 0)
        self.assertEqual(runner.calls, [])
        self.assertIn("gcloud run jobs execute csci599-a4-migrate", output.getvalue())

    def test_the_runbook_prints_the_module_guide(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            live.main(["runbook"])
        self.assertIn("getpass", output.getvalue())
        self.assertTrue(output.getvalue().isascii())


if __name__ == "__main__":
    unittest.main()
