"""Tests of evals/release/startup.py: the Cloud Run start-up cases of T-GATE-42, offline.

Standard library only. Every gcloud command goes to a stateful fake of Cloud Run (revisions, traffic, tags and the
template of each service) and every health request to a fake transport that answers as a service would without its
database or its secret; both are test doubles, never evidence of a live run. The project id, the revisions, the
digests and the identity token are synthetic. The cases themselves stay a live check of M10 whose evidence is the
result file of a live run (ADR 0040, item 5), never these tests.

Checks: T-GATE-42
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import app_path  # noqa: F401

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy.cloud import names  # noqa: E402
from deploy.cloud.live_record import Live, write_result  # noqa: E402
from deploy.cloud.live_web import KilledError, Response  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from evals.release import startup  # noqa: E402

PROJECT = "example-proj-123"
TOKEN = "fake.identity.token"
_LONG_DIGITS = re.compile(r"\d{10}")


def digest(word: str) -> str:
    counter = 0
    while True:
        text = hashlib.sha256(f"{word}-{counter}".encode()).hexdigest()
        if not _LONG_DIGITS.search(text):
            return "sha256:" + text
        counter += 1


def option(argv: Sequence[str], name: str) -> str | None:
    for part in argv:
        if part.startswith(f"{name}="):
            return part.split("=", 1)[1]
    return None


@dataclass
class Revision:
    name: str
    image: str
    cloudsql: bool
    secrets: frozenset[str]
    ready: bool = True


@dataclass
class Service:
    name: str
    template_cloudsql: bool = True
    template_secrets: frozenset[str] = frozenset({"A4_DB_PASSWORD", "A4_SESSION_SECRET"})
    revisions: dict[str, Revision] = field(default_factory=dict)
    traffic: list[dict[str, Any]] = field(default_factory=list)
    counter: int = 1
    latest_created: str = ""

    def latest_ready(self) -> str:
        ready = [name for name, revision in self.revisions.items() if revision.ready]
        return ready[-1]


class FakeCloud:
    """A test double of Cloud Run for the commands of startup.py, with a little state per service."""

    def __init__(self, *, routes_latest: bool = True) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.services: dict[str, Service] = {}
        self.not_ready_when: set[str] = set()  # "no-database" / "no-secret": the broken revision never gets ready
        self.fail: set[str] = set()  # words: a command holding all of them fails
        for service in names.SERVICES:
            image = names.IMAGE_OF_SERVICE[service]
            secrets = frozenset({"A4_DB_PASSWORD"}) if image == "counterparty" else Service.template_secrets
            state = Service(service, template_secrets=secrets)
            first = f"{service}-00001-abc"
            state.revisions[first] = Revision(first, self.reference(image), True, secrets)
            state.latest_created = first
            entry: dict[str, Any] = {"revisionName": first, "percent": 100}
            if routes_latest:
                entry["latestRevision"] = True
            state.traffic = [entry]
            self.services[service] = state

    @staticmethod
    def reference(image: str) -> str:
        return f"us-central1-docker.pkg.dev/{PROJECT}/csci599-a4/{image}@{digest(image)}"

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        command = tuple(argv)
        self.calls.append(command)
        joined = " ".join(command)
        if any(all(word in joined for word in rule.split("|")) for rule in self.fail):
            return Outcome(1, "", "ERROR: (gcloud) the fake refused this command")
        if command[:3] == ("gcloud", "auth", "print-identity-token"):
            return Outcome(0, TOKEN + "\n", "")
        if command[:4] == ("gcloud", "run", "services", "describe"):
            return self.ok(self.describe(self.services[command[4]]))
        if command[:4] == ("gcloud", "run", "revisions", "describe"):
            return self.describe_revision(command)
        if command[:4] == ("gcloud", "run", "services", "update"):
            return self.update(self.services[command[4]], command)
        if command[:4] == ("gcloud", "run", "services", "update-traffic"):
            return self.update_traffic(self.services[command[4]], command)
        if command[:4] == ("gcloud", "run", "revisions", "delete"):
            return self.delete(command[4])
        return Outcome(1, "", f"ERROR: (gcloud) no fake answer for: {joined}")

    @staticmethod
    def ok(data: Any) -> Outcome:
        return Outcome(0, json.dumps(data), "")

    def describe(self, state: Service) -> dict[str, Any]:
        return {
            "status": {
                "traffic": [dict(entry) for entry in state.traffic],
                "latestCreatedRevisionName": state.latest_created,
                "latestReadyRevisionName": state.latest_ready(),
            }
        }

    def find(self, revision: str) -> tuple[Service, Revision] | None:
        for state in self.services.values():
            if revision in state.revisions:
                return state, state.revisions[revision]
        return None

    def describe_revision(self, command: tuple[str, ...]) -> Outcome:
        found = self.find(command[4])
        if found is None:
            return Outcome(1, "", "ERROR: (gcloud) revision not found")
        _, revision = found
        if "conditions" in (option(command, "--format") or ""):
            status = "True" if revision.ready else "False"
            return self.ok(
                {"metadata": {"name": revision.name}, "status": {"conditions": [{"type": "Ready", "status": status}]}}
            )
        return self.ok(
            {
                "metadata": {"name": revision.name},
                "spec": {"containers": [{"image": revision.image}]},
                "status": {"imageDigest": revision.image},
            }
        )

    def update(self, state: Service, command: tuple[str, ...]) -> Outcome:
        if "--clear-cloudsql-instances" in command:
            state.template_cloudsql = False
        if option(command, "--set-cloudsql-instances"):
            state.template_cloudsql = True
        removed = option(command, "--remove-secrets")
        if removed:
            state.template_secrets = state.template_secrets - {removed}
        added = option(command, "--update-secrets")
        if added:
            state.template_secrets = state.template_secrets | {added.split("=", 1)[0]}
        if "--no-traffic" in command:
            for entry in state.traffic:
                if entry.pop("latestRevision", None):
                    entry["revisionName"] = state.latest_ready()
        state.counter += 1
        name = f"{state.name}-{state.counter:05d}-new"
        image = state.revisions[state.latest_created].image
        kind = "no-database" if not state.template_cloudsql else "no-secret"
        broken = not state.template_cloudsql or "A4_DB_PASSWORD" not in state.template_secrets
        ready = not (broken and kind in self.not_ready_when)
        state.revisions[name] = Revision(name, image, state.template_cloudsql, state.template_secrets, ready)
        state.latest_created = name
        tag = option(command, "--tag")
        if tag:
            state.traffic.append(
                {"tag": tag, "revisionName": name, "url": f"https://{tag}---{state.name}-x7y8z9-uc.a.run.app"}
            )
        if not ready:
            return Outcome(1, "", "ERROR: (gcloud) the revision is not ready")
        return Outcome(0, "", "")

    def update_traffic(self, state: Service, command: tuple[str, ...]) -> Outcome:
        tags = [entry for entry in state.traffic if entry.get("tag")]
        removed = option(command, "--remove-tags")
        if removed:
            state.traffic = [entry for entry in state.traffic if entry.get("tag") != removed]
            return Outcome(0, "", "")
        if "--to-latest" in command:
            state.traffic = [{"revisionName": state.latest_ready(), "percent": 100, "latestRevision": True}, *tags]
            return Outcome(0, "", "")
        target = option(command, "--to-revisions")
        if target:
            state.traffic = [{"revisionName": target.split("=", 1)[0], "percent": 100}, *tags]
            return Outcome(0, "", "")
        return Outcome(1, "", "ERROR: (gcloud) no traffic change")

    def delete(self, revision: str) -> Outcome:
        found = self.find(revision)
        if found is None:
            return Outcome(1, "", "ERROR: (gcloud) revision not found")
        state, _ = found
        if any(entry.get("revisionName") == revision and entry.get("percent") for entry in state.traffic):
            return Outcome(1, "", "ERROR: (gcloud) the revision serves traffic")
        del state.revisions[revision]
        state.traffic = [entry for entry in state.traffic if entry.get("revisionName") != revision]
        return Outcome(0, "", "")


class FakeTransport:
    """Answers GET /health of a tag URL as the service of that revision would, from the fake's state."""

    def __init__(self, cloud: FakeCloud, *, error: type[BaseException] | None = None, status: int = 200) -> None:
        self.cloud = cloud
        self.error = error
        self.status = status
        self.requests: list[tuple[str, Mapping[str, str]]] = []

    def send(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float) -> Response:
        self.requests.append((url, dict(headers)))
        if self.error is not None:
            raise self.error("the fake transport failed")
        host = url.split("//", 1)[1].split("/", 1)[0]
        tag, _, rest = host.partition("---")
        service = next(name for name in names.SERVICES if rest.startswith(f"{name}-"))
        state = self.cloud.services[service]
        revision_name = next(entry["revisionName"] for entry in state.traffic if entry.get("tag") == tag)
        revision = state.revisions[revision_name]
        if service == names.COUNTERPARTY and headers.get("Authorization") != f"Bearer {TOKEN}":
            return Response(403, {}, b"forbidden", 0.1)
        return Response(
            self.status, {"content-type": "application/json"}, json.dumps(self.report(revision)).encode(), 0.1
        )

    @staticmethod
    def report(revision: Revision) -> dict[str, Any]:
        def ok() -> dict[str, Any]:
            return {"state": "ok", "reason": None}

        dependencies = {"database": ok(), "secret:database": ok()}
        if "A4_DB_PASSWORD" not in revision.secrets:
            dependencies["secret:database"] = {"state": "degraded", "reason": "absent or malformed"}
            dependencies["database"] = {"state": "degraded", "reason": "no login attempted: secret:database is absent"}
        elif not revision.cloudsql:
            dependencies["database"] = {"state": "degraded", "reason": "probe failed: OperationalError"}
        degraded = any(entry["state"] != "ok" for entry in dependencies.values())
        return {"status": "degraded" if degraded else "ok", "dependencies": dependencies, "configuration_problems": []}


class Clock:
    def __init__(self) -> None:
        self.moment = datetime(2026, 12, 5, 1, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.moment += timedelta(seconds=1)
        return self.moment


def drill(cloud: FakeCloud, transport: FakeTransport) -> tuple[startup.Drill, list[float]]:
    slept: list[float] = []
    return (
        startup.Drill(Live(PROJECT, cloud), transport, "run-0042", clock=Clock(), sleep=slept.append, polls=3),
        slept,
    )


def verbs(calls: Sequence[tuple[str, ...]], service: str) -> list[str]:
    """The changing commands for one service, as short words, in order."""
    found = []
    for call in calls:
        if call[:4] == ("gcloud", "run", "services", "update") and call[4] == service:
            found.append("break" if any(part.startswith("--tag=") for part in call) else "restore-template")
        elif call[:4] == ("gcloud", "run", "services", "update-traffic") and call[4] == service:
            found.append("remove-tag" if option(call, "--remove-tags") else "routing")
        elif call[:4] == ("gcloud", "run", "revisions", "delete") and call[4].startswith(f"{service}-"):
            found.append("delete")
    return found


class CaseTests(unittest.TestCase):
    def test_six_cases_with_the_default_secret_of_each_service(self) -> None:
        chosen = startup.cases()
        self.assertEqual(len(chosen), 6)
        self.assertEqual(
            [(case.short, case.kind, case.broken) for case in chosen],
            [
                ("desk", "no-database", "database"),
                ("desk", "no-secret", "secret:database"),
                ("gate", "no-database", "database"),
                ("gate", "no-secret", "secret:database"),
                ("counterparty", "no-database", "database"),
                ("counterparty", "no-secret", "secret:database"),
            ],
        )
        self.assertTrue(all(case.variable in (None, "A4_DB_PASSWORD") for case in chosen))

    def test_another_secret_maps_to_its_health_dependency(self) -> None:
        chosen = startup.cases({"desk": "A4_SESSION_SECRET"})
        desk = next(case for case in chosen if case.short == "desk" and case.kind == "no-secret")
        self.assertEqual((desk.variable, desk.broken), ("A4_SESSION_SECRET", "secret:session"))

    def test_a_secret_the_service_does_not_mount_or_no_drill_names_is_refused(self) -> None:
        for choice in ({"counterparty": "A4_SESSION_SECRET"}, {"desk": "ANTHROPIC_API_KEY"}, {"tick": "X"}):
            with self.subTest(choice=choice), self.assertRaises(ValueError):
                startup.cases(choice)


class CommandTests(unittest.TestCase):
    def all_commands(self) -> list[tuple[str, ...]]:
        commands: list[tuple[str, ...]] = []
        for case in startup.cases({"desk": "A4_SESSION_SECRET"}) + startup.cases():
            tag = startup.tag_for(case, "run-0042")
            commands += [
                startup.broken_revision(PROJECT, case, tag),
                startup.restore_template(PROJECT, case),
                startup.remove_tag(PROJECT, case.service, tag),
                startup.restore_routing(PROJECT, case.service, None),
                startup.restore_routing(PROJECT, case.service, f"{case.service}-00001-abc"),
                startup.revision_conditions(PROJECT, f"{case.service}-00002-new"),
            ]
        return commands

    def test_every_command_is_value_free(self) -> None:
        secrets = set(names.ALL_SECRETS)
        for argv in self.all_commands():
            joined = " ".join(argv)
            with self.subTest(argv=joined):
                for flag in ("--set-env-vars", "--update-env-vars", "--set-secrets", "--remove-env-vars"):
                    self.assertNotIn(flag, joined)
                self.assertNotIn("A4_FAULTS", joined)
                removed = option(argv, "--remove-secrets")
                if removed is not None:
                    self.assertRegex(removed, r"^[A-Z0-9_]+$")
                added = option(argv, "--update-secrets")
                if added is not None:
                    variable, _, reference = added.partition("=")
                    self.assertRegex(variable, r"^[A-Z0-9_]+$")
                    name, _, version = reference.partition(":")
                    self.assertIn(name, secrets)
                    self.assertEqual(version, "latest")
                found = option(argv, "--format")
                if found is not None:
                    self.assertTrue(found.startswith("json("), found)
                self.assertIn(f"--project={PROJECT}", argv)
                self.assertIn(f"--region={names.REGION}", argv)

    def test_each_broken_revision_has_no_traffic_and_a_tag(self) -> None:
        for case in startup.cases():
            tag = startup.tag_for(case, "run-0042")
            argv = startup.broken_revision(PROJECT, case, tag)
            self.assertIn("--no-traffic", argv)
            self.assertIn(f"--tag={tag}", argv)
            self.assertRegex(tag, r"^[a-z][a-z0-9-]{0,45}$")
            expected = "--clear-cloudsql-instances" if case.kind == "no-database" else "--remove-secrets=A4_DB_PASSWORD"
            self.assertIn(expected, argv)
            self.assertIn("--no-traffic", startup.restore_template(PROJECT, case))

    def test_the_plan_names_every_command_and_runs_none(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            status = startup.main(["--run-id", "run-0042"])
        self.assertEqual(status, 0)
        printed = json.loads(out.getvalue())
        self.assertTrue(printed["dry_run"])
        self.assertEqual(len(printed["cases"]), 6)
        self.assertTrue(all(len(case["commands"]) == 11 for case in printed["cases"]))
        self.assertIn("--clear-cloudsql-instances", printed["cases"][0]["commands"][2])

    def test_live_without_a_project_or_an_output_is_bad_input(self) -> None:
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            self.assertEqual(startup.main(["--live"]), 2)
            self.assertEqual(startup.main(["--secret", "desk"]), 2)


class RunTests(unittest.TestCase):
    def test_six_of_six_pass_and_every_service_is_restored(self) -> None:
        cloud = FakeCloud()
        transport = FakeTransport(cloud)
        runner, _ = drill(cloud, transport)
        record = runner.run(startup.cases())
        self.assertTrue(record["passed"], json.dumps(record["criteria"], indent=1)[:3000])
        self.assertEqual(len(record["criteria"]), 7)
        for service in names.SERVICES:
            self.assertEqual(
                verbs(cloud.calls, service),
                ["break", "remove-tag", "restore-template", "delete", "routing"] * 2,
            )
            state = cloud.services[service]
            self.assertTrue(state.traffic[0].get("latestRevision"))
            self.assertFalse(any(entry.get("tag") for entry in state.traffic))
            self.assertTrue(all(revision.cloudsql for revision in state.revisions.values()))
            self.assertEqual(len(state.revisions), 3)
        deleted = [entry for entry in record["revisions"] if entry["action"] == "deleted"]
        self.assertEqual(len(deleted), 6)
        counterparty = [headers for url, headers in transport.requests if names.COUNTERPARTY in url]
        self.assertTrue(counterparty and all(headers.get("Authorization") for headers in counterparty))

    def test_a_failing_probe_still_removes_the_tag_deletes_the_revision_and_restores_the_routing(self) -> None:
        cloud = FakeCloud()
        runner, slept = drill(cloud, FakeTransport(cloud, error=KilledError))
        record = runner.run(startup.cases()[:1])
        self.assertFalse(record["passed"])
        criteria = {item["id"]: item for item in record["criteria"]}
        self.assertIs(criteria["desk-no-database"]["passed"], False)
        self.assertIs(criteria["restored"]["passed"], True)
        self.assertEqual(
            verbs(cloud.calls, names.DESK), ["break", "remove-tag", "restore-template", "delete", "routing"]
        )
        self.assertEqual(slept, [startup.PROBE_INTERVAL_SECONDS] * 2)
        self.assertIn("KilledError", record["cases"][0]["polls"][-1]["error"])

    def test_a_failing_read_of_the_conditions_fails_the_case_and_the_cleanup_still_runs(self) -> None:
        cloud = FakeCloud()
        cloud.fail.add("revisions|describe|conditions")
        runner, _ = drill(cloud, FakeTransport(cloud))
        record = runner.run(startup.cases()[2:3])
        case = record["cases"][0]
        self.assertIsNone(case["ready"])
        self.assertIs(case["verdict"]["pass"], False)
        self.assertEqual(
            verbs(cloud.calls, names.GATE), ["break", "remove-tag", "restore-template", "delete", "routing"]
        )

    def test_an_unexpected_error_in_the_probe_still_restores(self) -> None:
        cloud = FakeCloud()
        runner, _ = drill(cloud, FakeTransport(cloud, error=RuntimeError))
        with self.assertRaises(RuntimeError):
            runner.run_case(startup.cases()[0])
        self.assertEqual(
            verbs(cloud.calls, names.DESK), ["break", "remove-tag", "restore-template", "delete", "routing"]
        )

    def test_a_broken_revision_that_never_gets_ready_fails_its_case(self) -> None:
        cloud = FakeCloud()
        cloud.not_ready_when.add("no-database")
        runner, _ = drill(cloud, FakeTransport(cloud))
        record = runner.run(startup.cases()[:2])
        criteria = {item["id"]: item for item in record["criteria"]}
        self.assertIs(criteria["desk-no-database"]["passed"], False)
        self.assertTrue(any("not ready" in failure for failure in criteria["desk-no-database"]["measured"]["failures"]))
        self.assertIs(criteria["desk-no-secret"]["passed"], True)
        self.assertIs(criteria["restored"]["passed"], True)

    def test_a_health_answer_that_is_not_200_fails(self) -> None:
        cloud = FakeCloud()
        runner, _ = drill(cloud, FakeTransport(cloud, status=503))
        record = runner.run(startup.cases()[1:2])
        self.assertIs(record["criteria"][0]["passed"], False)

    def test_a_template_that_cannot_be_restored_keeps_the_broken_revision_and_the_old_routing(self) -> None:
        cloud = FakeCloud()
        cloud.fail.add("services|update|--set-cloudsql-instances")
        runner, _ = drill(cloud, FakeTransport(cloud))
        record = runner.run(startup.cases()[:1])
        restore = record["cases"][0]["restore"]
        self.assertFalse(restore["template_restored"])
        self.assertFalse(restore["broken_revision_deleted"])
        self.assertIn("owner must redeploy", restore["note"])
        self.assertEqual(verbs(cloud.calls, names.DESK), ["break", "remove-tag", "restore-template"])
        self.assertEqual(
            cloud.services[names.DESK].traffic, [{"revisionName": f"{names.DESK}-00001-abc", "percent": 100}]
        )
        self.assertIs({item["id"]: item for item in record["criteria"]}["restored"]["passed"], False)

    def test_a_service_pinned_to_a_revision_gets_its_pin_back(self) -> None:
        cloud = FakeCloud(routes_latest=False)
        runner, _ = drill(cloud, FakeTransport(cloud))
        record = runner.run(startup.cases()[4:6])
        self.assertTrue(record["passed"], json.dumps(record["criteria"], indent=1)[:2000])
        routing = [
            call
            for call in cloud.calls
            if call[:4] == ("gcloud", "run", "services", "update-traffic") and option(call, "--to-revisions")
        ]
        self.assertEqual(len(routing), 2)
        self.assertEqual(option(routing[0], "--to-revisions"), f"{names.COUNTERPARTY}-00001-abc=100")

    def test_no_revision_at_100_percent_creates_nothing(self) -> None:
        cloud = FakeCloud()
        cloud.services[names.DESK].traffic = [
            {"revisionName": f"{names.DESK}-00001-abc", "percent": 60},
            {"revisionName": f"{names.DESK}-00001-abc", "percent": 40},
        ]
        runner, _ = drill(cloud, FakeTransport(cloud))
        record = runner.run(startup.cases()[:1])
        self.assertIsNone(record["criteria"][0]["passed"])
        self.assertEqual(verbs(cloud.calls, names.DESK), [])

    def test_a_created_revision_whose_name_cannot_be_read_is_not_counted_as_restored(self) -> None:
        cloud = FakeCloud()
        original = cloud.run
        seen: list[int] = []

        def run(argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
            if tuple(argv[:4]) == ("gcloud", "run", "services", "describe"):
                seen.append(1)
                if len(seen) == 2:  # the read right after the broken revision was created
                    return Outcome(1, "", "ERROR: (gcloud) the fake refused this command")
            return original(argv, stdin=stdin)

        cloud.run = run  # type: ignore[method-assign]
        runner, _ = drill(cloud, FakeTransport(cloud))
        record = runner.run(startup.cases()[:1])
        criteria = {item["id"]: item for item in record["criteria"]}
        self.assertIs(criteria["desk-no-database"]["passed"], False)
        self.assertIs(criteria["restored"]["passed"], False)
        self.assertEqual(verbs(cloud.calls, names.DESK), ["break", "remove-tag", "restore-template", "routing"])

    def test_the_written_result_holds_no_project_id_no_run_app_address_and_no_token(self) -> None:
        cloud = FakeCloud()
        live = Live(PROJECT, cloud)
        record = startup.Drill(
            live, FakeTransport(cloud), "run-0042", clock=Clock(), sleep=lambda _: None, polls=2
        ).run(startup.cases())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "result.json"
            text = write_result(path, record, live)
            self.assertNotIn(PROJECT, text)
            self.assertNotIn("run.app", text)
            self.assertNotIn(TOKEN, text)
            self.assertTrue(path.read_bytes().isascii())
            with self.assertRaises(FileExistsError):
                write_result(path, record, live)


if __name__ == "__main__":
    unittest.main()
