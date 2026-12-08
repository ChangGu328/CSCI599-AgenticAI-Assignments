"""Tests of the incident drill of T-DEP-04 (evals/release/incident_drill.py), offline. Standard library only.

Every gcloud command goes to a recording fake runner, a test double that keeps the uptime check, the alert policy, the
alerts of the policy, gate's revision, image and IAM policy and synthetic structured log entries of the three services
in memory, and opens and closes an incident a few polls after gate's public access is removed and added back; the
clock is a test double too, moved on by the sleeps. The project id, the check and policy ids, the channel id, the
service-account addresses, the revisions, the build ids and the digests are synthetic. Nothing here is evidence of a
live run: the drill on the release candidate keeps its own evidence (ADR 0040, item 5).

Checks: T-DEP-04
"""

from __future__ import annotations

import ast
import contextlib
import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy.cloud import monitoring, names  # noqa: E402
from deploy.cloud.commands import RUN_INVOKER  # noqa: E402
from deploy.cloud.live_record import Criterion, Live, iso  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from evals.release import incident_drill  # noqa: E402

PROJECT = "csci599-a4-tests"
REGION = names.REGION
CHECK_ID = "csci599-a4-gate-health-AbC123"
CHANNEL = "4242424242"
POLICY_NAME = f"projects/{PROJECT}/alertPolicies/7001"
REVISION = f"{names.GATE}-00007-abc"
IMAGE = f"{REGION}-docker.pkg.dev/{PROJECT}/{names.REPOSITORY}/gate@sha256:" + "ab" * 32
START = datetime(2026, 12, 5, 18, 0, tzinfo=UTC)
AT = "@"
DISABLED = (
    "ERROR: (gcloud.monitoring.uptime.list-configs) PERMISSION_DENIED: Cloud Monitoring API has not been used in "
    "project 1 before or it is disabled.\n  reason: SERVICE_DISABLED"
)
CHECK = monitoring.load_uptime_check()
POLICY = monitoring.load_alert_policy(check=CHECK)
DISPLAY_NAME = str(POLICY["displayName"])
WRITES = ("remove-iam-policy-binding", "add-iam-policy-binding")
BUILD = "rc-" + hashlib.sha1(b"release-candidate").hexdigest()[:12]
OLD_BUILD = "rc-" + hashlib.sha1(b"earlier-build").hexdigest()[:12]
LOG_MESSAGE = "a log message the drill must never read"


def log_entry(service: str, severity: str | None = "INFO", build_id: str = BUILD) -> dict[str, Any]:
    """A structured log entry as Cloud Logging stores a JSON line of a service; the message is never asked for."""
    entry: dict[str, Any] = {
        "timestamp": iso(START + timedelta(minutes=1)),
        "resource": {"labels": {"service_name": service, "revision_name": f"{service}-00007-abc"}},
        "jsonPayload": {"build_id": build_id, "service": names.IMAGE_OF_SERVICE[service], "message": LOG_MESSAGE},
    }
    if severity is not None:
        entry["severity"] = severity
    return entry


def check_item() -> dict[str, Any]:
    """An uptime check as the Cloud Monitoring API lists it, with its enum spellings."""
    return {
        "name": f"projects/{PROJECT}/uptimeCheckConfigs/{CHECK_ID}",
        "displayName": CHECK["display_name"],
        "period": "900s",
        "timeout": "60s",
        "selectedRegions": ["USA_VIRGINIA", "USA_IOWA", "USA_OREGON"],
        "userLabels": dict(names.LABELS),
        "monitoredResource": {"type": "uptime_url"},
        "httpCheck": {"path": "/health", "port": 443, "useSsl": True, "validateSsl": True, "requestMethod": "GET"},
        "contentMatchers": [
            {
                "content": '"ok"',  # as the Monitoring API lists it: a JSON value (ADR 0167)
                "matcher": "MATCHES_JSON_PATH",
                "jsonPathMatcher": {"jsonPath": "$.status", "jsonMatcher": "EXACT_MATCH"},
            }
        ],
    }


def policy_item(check_id: str = CHECK_ID, channels: int = 1) -> dict[str, Any]:
    policy: dict[str, Any] = json.loads(monitoring.render_policy(POLICY, check_id))
    policy["name"] = POLICY_NAME
    policy["notificationChannels"] = [f"projects/{PROJECT}/notificationChannels/{CHANNEL}"] * channels
    return policy


def iam_policy(public: bool) -> dict[str, Any]:
    """gate's IAM policy with service-account addresses that hold the project id, a person's address and an etag."""
    invokers = [
        f"serviceAccount:{account}{AT}{PROJECT}.iam.gserviceaccount.com" for account in (names.DESK, names.SCHED)
    ]
    return {
        "bindings": [
            {"role": RUN_INVOKER, "members": [*invokers, *(["allUsers"] if public else [])]},
            {"role": "roles/run.admin", "members": ["user:owner" + AT + "example.invalid"]},
        ],
        "etag": "BwYsyntheticEtag=",
    }


def alert(state: str, opened: datetime, closed: datetime | None = None) -> dict[str, Any]:
    """An alert as the API holds it; the drill's format never asks for its name or its policy's name."""
    item: dict[str, Any] = {
        "name": f"projects/{PROJECT}/alerts/0.synthetic",
        "state": state,
        "openTime": iso(opened),
        "policy": {"displayName": DISPLAY_NAME, "name": POLICY_NAME},
    }
    if closed is not None:
        item["closeTime"] = iso(closed)
    return item


class FakeClock:
    """A test double for the clock and the sleep: each sleep moves the clock on."""

    def __init__(self) -> None:
        self.now = START
        self.slept: list[float] = []

    def __call__(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += timedelta(seconds=seconds)


class FakeCloud:
    """A recording test double for gcloud. The incident opens on the open_after-th poll after gate's public access
    was removed and closes on the close_after-th poll after it was added back (None: never)."""

    def __init__(self, clock: FakeClock, *, open_after: int | None = 2, close_after: int | None = 3) -> None:
        self.clock = clock
        self.open_after = open_after
        self.close_after = close_after
        self.calls: list[tuple[str, ...]] = []
        self.checks: list[dict[str, Any]] = [check_item()]
        self.policies: list[dict[str, Any]] = [policy_item()]
        self.earlier: list[dict[str, Any]] = []
        self.incident: dict[str, Any] | None = None
        self.public = True
        self.restored = False
        self.closed_polls = 0
        self.restored_polls = 0
        self.revision = REVISION
        self.image = IMAGE
        self.new_revision = False
        self.new_image = False
        self.removal_status = 0
        self.removal_ignored = False
        self.fail_restore = 0
        self.uptime_answer: Outcome | None = None
        self.describe_answer: Outcome | None = None
        self.policy_answer: Outcome | None = None
        self.error_while_closed: Exception | None = None
        self.logs: dict[str, list[dict[str, Any]]] = {service: [log_entry(service)] for service in names.SERVICES}
        self.log_answer: Outcome | None = None

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        a = tuple(argv)
        self.calls.append(a)
        self.clock.now += timedelta(seconds=2)
        if a[:4] == ("gcloud", "monitoring", "uptime", "list-configs"):
            return self.uptime_answer or Outcome(0, json.dumps(self.checks), "")
        if a[:4] == ("gcloud", "monitoring", "policies", "list"):
            return Outcome(0, json.dumps(self.policies), "")
        if a[:4] == ("gcloud", "monitoring", "alerts", "list"):
            return self.alerts()
        if a[:4] == ("gcloud", "run", "services", "describe"):
            status = {"latestReadyRevisionName": self.revision, "latestCreatedRevisionName": self.revision}
            spec = {"template": {"spec": {"containers": [{"image": self.image}]}}}
            return self.describe_answer or Outcome(0, json.dumps({"status": status, "spec": spec}), "")
        if a[:4] == ("gcloud", "run", "services", "get-iam-policy"):
            return self.policy_answer or Outcome(0, json.dumps(iam_policy(self.public)), "")
        if a[:3] == ("gcloud", "run", "services") and a[3] in WRITES:
            return self.write(a[3].split("-", 1)[0])
        if a[:3] == ("gcloud", "logging", "read"):
            service = next(name for name in names.SERVICES if f'service_name="{name}"' in a[3])
            return self.log_answer or Outcome(0, json.dumps(self.logs[service]), "")
        return Outcome(2, "", "unexpected command")

    def write(self, verb: str) -> Outcome:
        """remove or add the allUsers binding; a failure prints an address, which the drill must never keep."""
        denied = "ERROR: (gcloud.run.services) [owner" + AT + "example.invalid] PERMISSION_DENIED"
        if verb == "remove" and self.removal_status:
            return Outcome(self.removal_status, "", denied)
        if verb == "add" and self.fail_restore > 0:
            self.fail_restore -= 1
            return Outcome(1, "", denied)
        if verb == "remove" and not self.removal_ignored:
            self.public = False
        if verb == "add":
            self.restored = not self.public
            self.public = True
        if self.new_revision:
            self.revision = f"{names.GATE}-00008-xyz"
        if self.new_image:
            self.image = IMAGE.replace("ab" * 32, "cd" * 32)
        return Outcome(0, json.dumps(iam_policy(self.public)), "")

    def alerts(self) -> Outcome:
        if not self.public:
            if self.error_while_closed is not None:
                raise self.error_while_closed
            self.closed_polls += 1
            if self.open_after is not None and self.closed_polls >= self.open_after and self.incident is None:
                self.incident = alert("OPEN", self.clock.now)
        elif self.restored and self.incident is not None and self.incident["state"] == "OPEN":
            self.restored_polls += 1
            if self.close_after is not None and self.restored_polls >= self.close_after:
                self.incident.update(state="CLOSED", closeTime=iso(self.clock.now))
        listed = self.earlier + ([self.incident] if self.incident is not None else [])
        return Outcome(0, json.dumps(listed), "")

    def writes(self) -> list[str]:
        return [call[3].split("-", 1)[0] for call in self.calls if len(call) > 3 and call[3] in WRITES]


def by_id(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {criterion["id"]: criterion for criterion in record["criteria"]}


def listing(*items: dict[str, Any], view: Any = monitoring.uptime_view) -> dict[str, Any]:
    return {"views": [view(item) for item in items], "error": None, "api_disabled": False}


class CommandTests(unittest.TestCase):
    def test_the_failure_removes_gates_public_binding_without_printing_the_policy(self) -> None:
        self.assertEqual(
            incident_drill.public_access(PROJECT, REGION, "remove"),
            (
                "gcloud",
                "run",
                "services",
                "remove-iam-policy-binding",
                names.GATE,
                "--member=allUsers",
                f"--role={RUN_INVOKER}",
                f"--region={REGION}",
                f"--project={PROJECT}",
                "--format=none",
                "--quiet",
            ),
        )
        restore = incident_drill.public_access(PROJECT, REGION, "add")
        self.assertEqual(restore[3], "add-iam-policy-binding")
        self.assertIn("--member=allUsers", restore)
        self.assertIn("--format=none", restore)
        for verb in ("set", "delete", ""):
            with self.subTest(verb=verb), self.assertRaises(ValueError):
                incident_drill.public_access(PROJECT, REGION, verb)

    def test_the_reads_are_value_free(self) -> None:
        argv = incident_drill.list_alerts(PROJECT, DISPLAY_NAME)
        self.assertEqual(argv[:4], ("gcloud", "monitoring", "alerts", "list"))
        self.assertIn('--filter=policy.display_name="csci599-a4-gate-health-failing"', argv)
        self.assertIn("--format=json(state,openTime,closeTime,policy.displayName)", argv)
        fields = argv[-1].removeprefix("--format=json(").removesuffix(")").split(",")
        self.assertNotIn("name", fields)
        self.assertNotIn("policy.name", fields)
        describe = incident_drill.gate_state(PROJECT, REGION)
        self.assertEqual(describe[:5], ("gcloud", "run", "services", "describe", names.GATE))
        self.assertNotIn("env", describe[-1])
        self.assertEqual(incident_drill.gate_policy(PROJECT, REGION)[3:5], ("get-iam-policy", names.GATE))
        self.assertIn("--format=json(bindings)", incident_drill.gate_policy(PROJECT, REGION))

    def test_only_allusers_on_the_invoker_role_counts_as_public(self) -> None:
        self.assertTrue(incident_drill.all_users_invoker(iam_policy(True)))
        self.assertFalse(incident_drill.all_users_invoker(iam_policy(False)))
        others: tuple[dict[str, Any], ...] = (
            {"bindings": [{"role": RUN_INVOKER, "members": ["allAuthenticatedUsers"]}]},
            {"bindings": [{"role": "roles/run.viewer", "members": ["allUsers"]}]},
            {"bindings": []},
            {},
        )
        for policy in others:
            with self.subTest(policy=policy):
                self.assertFalse(incident_drill.all_users_invoker(policy))

    def test_a_dry_run_prints_the_plan_and_runs_nothing(self) -> None:
        clock = FakeClock()
        cloud = FakeCloud(clock)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = incident_drill.main(["--project", PROJECT], live=Live(PROJECT, cloud), sleep=clock.sleep)
        self.assertEqual(status, 0)
        self.assertEqual(cloud.calls, [])
        printed = out.getvalue()
        for text in (*WRITES, "get-iam-policy", "<t-removed>", "<t-restored>", "no case is running", "<t-start>"):
            self.assertIn(text, printed)
        self.assertEqual(printed.count("gcloud logging read"), 3)
        self.assertNotIn("ingress", printed)
        self.assertLess(printed.index(WRITES[0]), printed.index(WRITES[1]))


class ContactScanTests(unittest.TestCase):
    def test_synthetic_contact_details_are_found(self) -> None:
        emails = ("page the clerk at clerk" + AT + "example.invalid", "write to ops" + AT + "csci599.test")
        phones = (
            "call +1 (213) 555-0100",
            "call (213) 555-0100 at night",
            "fax 213-555-0101",
            "office +44 20 7946 0958",
            "sms +12135550100.",
        )
        for line in emails:
            with self.subTest(line=line):
                self.assertEqual(incident_drill.contact_lines(line)["email_addresses"], [1])
        for line in phones:
            with self.subTest(line=line):
                self.assertEqual(incident_drill.contact_lines(line)["phone_numbers"], [1])

    def test_digests_versions_ids_and_times_are_not_contact_details(self) -> None:
        negatives = (
            "FROM python:3.13-slim@sha256:e48f59cd1234567890" + "ab" * 23,
            "image: pgvector/pgvector:pg17@sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd",
            "version 1.0.0+20261205 and gcloud 586.0.0, ruff 0.17.6",
            "case 0b6f3c1e-5d0a-4c1e-9a51-7f2d3c4b5a61 on revision csci599-a4-gate-00002-abc",
            "opened 2026-12-05T18:00:00+00:00, offset +0530",
            "policy projects/p/alertPolicies/14012345678901234567 and number 424242424242",
            "count = count + 1000000; ratio = +1.000000001",
            "ids 123-456-78901 and 1234-567-8901",
            '@dataclass; f"{account}@{project}.iam.gserviceaccount.com"',
            "listen 127.0.0.1:8080; schedule */5 * * * *",
        )
        for line in negatives:
            with self.subTest(line=line):
                found = incident_drill.contact_lines(line)
                self.assertEqual((found["email_addresses"], found["phone_numbers"]), ([], []))

    def test_a_service_account_identity_is_listed_apart(self) -> None:
        found = incident_drill.contact_lines("x\ncsci599-a4-desk" + AT + "PROJECT.iam.gserviceaccount.com")
        self.assertEqual(found, {"email_addresses": [], "phone_numbers": [], "service_identities": [2]})

    def test_the_monitoring_module_samples_are_found_too(self) -> None:
        for line in ("call +1 (213) 555-0100", "write to clerk" + AT + "example.invalid"):
            with self.subTest(line=line):
                self.assertTrue(monitoring.contact_details(line))
                found = incident_drill.contact_lines(line)
                self.assertTrue(found["email_addresses"] or found["phone_numbers"])

    def test_a_finding_is_reported_by_file_and_line_only(self) -> None:
        secret_line = "escalate to oncall" + AT + "example.invalid"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "deploy").mkdir()
            (root / "deploy" / "notes.txt").write_text(f"a\nb\n{secret_line}\n", encoding="ascii")
            (root / "deploy" / "blob.bin").write_bytes(b"\xff\xfe\x00")
            scan = incident_drill.scan_contacts(root, ["deploy/notes.txt", "deploy/blob.bin", "deploy/gone.txt"])
        criterion = incident_drill.contacts_criterion({"listing": "test", **scan})
        self.assertFalse(criterion.passed)
        self.assertEqual(criterion.measured["findings"]["email_addresses"], [{"file": "deploy/notes.txt", "line": 3}])
        self.assertEqual(criterion.measured["not_text"], ["deploy/blob.bin"])
        self.assertEqual(criterion.measured["files_scanned"], 1)
        self.assertNotIn("oncall", json.dumps(criterion.as_json()))

    def test_the_deploy_tree_holds_no_contact_detail(self) -> None:
        criterion = incident_drill.contacts_criterion(incident_drill.current_scan())
        self.assertTrue(criterion.passed, criterion.measured)
        self.assertGreater(criterion.measured["files_scanned"], 2)

    def test_outside_a_checkout_the_walk_skips_caches_and_local_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for relative in ("deploy/a.txt", "deploy/__pycache__/a.pyc", "deploy/compose/local-secrets/s"):
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).write_text("x\n", encoding="ascii")
            files, method = incident_drill.deploy_files(root)
        self.assertEqual(files, ["deploy/a.txt"])
        self.assertIn("walk", method)

    def test_the_static_subcommand_runs_offline(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "static.json"
            with contextlib.redirect_stdout(io.StringIO()) as printed:
                status = incident_drill.main(["static", "--out", str(path)])
            record = json.loads(path.read_text(encoding="ascii"))
            self.assertEqual(status, 0)
            self.assertIn("0 email addresses, 0 phone numbers", printed.getvalue())
            self.assertEqual(record["check"], "T-DEP-04")
            self.assertTrue(record["passed"])
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                incident_drill.main(["static", "--out", str(path)])
            self.assertEqual(raised.exception.code, 2)


class CriterionTests(unittest.TestCase):
    def test_the_listed_check_must_equal_the_definition(self) -> None:
        self.assertTrue(incident_drill.uptime_criterion(listing(check_item()), CHECK).passed)
        variants: dict[str, dict[str, Any]] = {
            "another period": {"period": "300s"},
            "two regions": {"selectedRegions": ["USA_IOWA", "USA_OREGON"]},
            "another path": {"httpCheck": {"path": "/healthz"}},
            "another content": {"contentMatchers": [{"content": "OK", "matcher": "MATCHES_JSON_PATH"}]},
            "no matcher": {"contentMatchers": []},
            "another name": {"displayName": "csci599-a4-desk-health"},
        }
        for label, change in variants.items():
            with self.subTest(label):
                criterion = incident_drill.uptime_criterion(listing(check_item() | change), CHECK)
                self.assertFalse(criterion.passed)
        unlisted = incident_drill.uptime_criterion({"views": [], "error": "the listing exited 1"}, CHECK)
        self.assertIsNone(unlisted.passed)
        disabled = incident_drill.uptime_criterion({"views": [], "error": None, "api_disabled": True}, CHECK)
        self.assertFalse(disabled.passed)
        self.assertIn("not enabled", str(disabled.note))

    def test_the_policy_must_be_enabled_name_the_check_and_have_a_channel(self) -> None:
        def criterion(item: dict[str, Any]) -> Criterion:
            return incident_drill.policy_criterion(listing(item, view=incident_drill.policy_row), POLICY, [CHECK_ID])

        good = criterion(policy_item())
        self.assertTrue(good.passed)
        self.assertEqual(good.measured["listed"][0]["channels"], 1)
        self.assertNotIn(CHANNEL, json.dumps(good.as_json()))
        self.assertNotIn("7001", json.dumps(good.as_json()))
        disabled = policy_item()
        disabled["enabled"] = False
        variants = {
            "another check": policy_item("csci599-a4-gate-health-Other9"),
            "no channel": policy_item(channels=0),
            "disabled": disabled,
            "another name": policy_item() | {"displayName": "csci599-a4-other"},
        }
        for label, item in variants.items():
            with self.subTest(label):
                self.assertFalse(criterion(item).passed)

    def test_the_incident_opens_after_the_removal_and_closes_after_the_restore(self) -> None:
        removed, restored = START, START + timedelta(minutes=20)
        window: dict[str, Any] = {
            "induced": True,
            "removed_at": iso(removed),
            "restored_at": iso(restored),
            "open_timeout_minutes": 40.0,
            "close_timeout_minutes": 60.0,
            "restore": {"passed": True},
            "open_wait": {"seen": True},
            "close_wait": {"seen": False, "timed_out": True},
        }
        late = timedelta(minutes=5)
        wrong = [
            incident_drill.alert_view(alert("CLOSED", removed - late, restored + late)),
            incident_drill.alert_view(alert("OPEN", removed + late)),
            incident_drill.alert_view(alert("CLOSED", removed + late, restored - late)),
        ]
        failed = incident_drill.incident_criterion(window | {"alerts": wrong})
        self.assertFalse(failed.passed)
        self.assertIn("did not close within 60 minutes", str(failed.note))
        right = incident_drill.alert_view(alert("CLOSED", removed, restored + late))
        self.assertTrue(incident_drill.incident_criterion(window | {"alerts": [*wrong, right]}).passed)
        skipped = incident_drill.incident_criterion({"induced": False, "not_induced_because": ["a reason"]})
        self.assertIsNone(skipped.passed)
        self.assertIn("a reason", str(skipped.note))

    def test_public_access_must_be_on_off_on(self) -> None:
        public, closed = {"read": True, "public": True}, {"read": True, "public": False}
        window = {"induced": True, "public_during": closed, "public_after": public}
        self.assertTrue(incident_drill.public_criterion(public, window).passed)
        stuck = incident_drill.public_criterion(public, window | {"public_after": closed})
        self.assertFalse(stuck.passed)
        self.assertIn("not public after the restore", str(stuck.note))
        self.assertFalse(incident_drill.public_criterion(public, window | {"public_during": public}).passed)
        self.assertIsNone(incident_drill.public_criterion(closed, {"induced": False}).passed)

    def test_gate_unchanged_compares_the_revisions_and_the_image(self) -> None:
        data: dict[str, Any] = {
            "status": {"latestReadyRevisionName": REVISION, "latestCreatedRevisionName": REVISION},
            "spec": {"template": {"spec": {"containers": [{"image": IMAGE}]}}},
        }
        before = incident_drill.gate_snapshot(data, None)
        self.assertEqual(before["image_digest"], "sha256:" + "ab" * 32)
        self.assertNotIn(AT, json.dumps(before))
        self.assertTrue(incident_drill.gate_criterion(before, before).passed)
        for path, value in (
            (("status", "latestCreatedRevisionName"), f"{names.GATE}-00008-xyz"),
            (("spec", "template", "spec", "containers"), [{"image": IMAGE.replace("/gate@", "/other@")}]),
        ):
            with self.subTest(path=path):
                newer = copy.deepcopy(data)
                target = newer
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                after = incident_drill.gate_snapshot(newer, None)
                self.assertFalse(incident_drill.gate_criterion(before, after).passed)
        unread = incident_drill.gate_snapshot(None, "exit status 1")
        self.assertIsNone(incident_drill.gate_criterion(before, unread).passed)


class DrillTests(unittest.TestCase):
    def drill(
        self,
        cloud: FakeCloud,
        *extra: str,
        sleep: incident_drill.Sleep | None = None,
        build_ids: Sequence[str] = (BUILD,),
    ) -> tuple[int, dict[str, Any], str, str]:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "drill.json"
            arguments = ["--project", PROJECT, "--live", "--out", str(path), "--open-timeout", "10"]
            arguments += ["--close-timeout", "10", *extra]
            for build_id in build_ids:
                arguments += ["--build-id", build_id]
            errors = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
                status = incident_drill.main(
                    arguments, live=Live(PROJECT, cloud), sleep=sleep or cloud.clock.sleep, clock=cloud.clock
                )
            text = path.read_text(encoding="ascii")
        return status, json.loads(text), text, errors.getvalue()

    def assert_restored_after_removal(self, cloud: FakeCloud) -> None:
        self.assertEqual(cloud.writes()[0], "remove")
        self.assertEqual(cloud.writes()[-1], "add")
        self.assertTrue(cloud.public)

    def test_a_drill_whose_incident_opens_and_closes_passes(self) -> None:
        cloud = FakeCloud(FakeClock())
        status, record, text, _ = self.drill(cloud)
        criteria = by_id(record)
        self.assertEqual(status, 0, criteria)
        self.assertTrue(record["passed"] and record["complete"])
        self.assertEqual(
            list(criteria),
            [
                "uptime_check_defined",
                "alert_policy_with_channel",
                "no_contact_details_in_deploy",
                "gate_unchanged",
                "public_access_restored",
                "incident_opened_and_closed",
                "structured_logs",
            ],
        )
        self.assertEqual(cloud.writes(), ["remove", "add"])
        kinds = [call[3] for call in cloud.calls]
        removal = kinds.index(WRITES[0])
        restore = kinds.index(WRITES[1])
        self.assertEqual(kinds[removal - 2 : removal], ["describe", "get-iam-policy"])
        self.assertEqual(kinds[removal + 1 : restore], ["get-iam-policy", "list", "list"])
        self.assertEqual(kinds[restore + 1], "get-iam-policy")
        self.assertEqual(kinds[-4], "describe")
        self.assertEqual([call[:3] for call in cloud.calls[-3:]], [("gcloud", "logging", "read")] * 3)
        self.assertEqual(
            criteria["public_access_restored"]["measured"], {"before": True, "during": False, "after": True}
        )
        self.assertEqual(criteria["incident_opened_and_closed"]["measured"]["alert"]["state"], "CLOSED")
        self.assertIn("ab" * 32, text)
        self.assertIn("every line", record["out_of_scope"])
        logs = criteria["structured_logs"]
        self.assertTrue(logs["passed"])
        self.assertEqual(logs["measured"]["window"]["start"], iso(START))
        self.assertEqual({row["matching"] for row in logs["measured"]["services"].values()}, {1})
        self.assertNotIn(LOG_MESSAGE, text)

    def test_a_policy_with_service_account_addresses_leaves_no_address_or_project_id_in_the_record(self) -> None:
        cloud = FakeCloud(FakeClock())
        cloud.removal_status = 1  # the failed removal prints an address on standard error
        _, _, text, _ = self.drill(cloud)
        for value in (AT, PROJECT, "serviceAccount", 'allUsers"', "etag", "BwYsyntheticEtag", CHANNEL):
            self.assertNotIn(value, text)
        _, _, text, _ = self.drill(FakeCloud(FakeClock()))
        for value in (AT, PROJECT, "serviceAccount", "BwYsyntheticEtag", "alertPolicies", "/alerts/"):
            self.assertNotIn(value, text)

    def test_without_an_incident_the_open_wait_times_out_and_public_access_is_restored(self) -> None:
        cloud = FakeCloud(FakeClock(), open_after=None)
        cloud.earlier = [alert("CLOSED", START - timedelta(days=1), START - timedelta(hours=20))]
        status, record, _, _ = self.drill(cloud)
        incident = by_id(record)["incident_opened_and_closed"]
        self.assertEqual(status, 1)
        self.assertIs(incident["passed"], False)
        self.assertIn("no incident of the policy opened within 10 minutes", incident["note"])
        self.assert_restored_after_removal(cloud)
        self.assertTrue(by_id(record)["public_access_restored"]["passed"])
        self.assertTrue(record["observations"]["window"]["open_wait"]["timed_out"])
        self.assertNotIn("close_wait", record["observations"]["window"])

    def test_an_incident_that_does_not_close_fails_after_the_close_timeout(self) -> None:
        cloud = FakeCloud(FakeClock(), close_after=None)
        status, record, _, _ = self.drill(cloud)
        self.assertEqual(status, 1)
        self.assertIn("did not close within 10 minutes", by_id(record)["incident_opened_and_closed"]["note"])
        self.assert_restored_after_removal(cloud)

    def test_an_interrupt_restores_public_access_and_still_writes_the_result(self) -> None:
        def interrupt(_seconds: float) -> None:
            raise KeyboardInterrupt

        cloud = FakeCloud(FakeClock(), open_after=5)
        status, record, _, _ = self.drill(cloud, sleep=interrupt)
        self.assertEqual(status, 1)
        self.assertIn("interrupted", by_id(record)["incident_opened_and_closed"]["note"])
        self.assert_restored_after_removal(cloud)

    def test_an_error_restores_public_access(self) -> None:
        cloud = FakeCloud(FakeClock())
        cloud.error_while_closed = RuntimeError("synthetic failure")
        status, record, _, _ = self.drill(cloud)
        self.assertEqual(status, 1)
        self.assertIn("RuntimeError", by_id(record)["incident_opened_and_closed"]["note"])
        self.assert_restored_after_removal(cloud)

    def test_a_failed_removal_is_still_followed_by_a_restore(self) -> None:
        cloud = FakeCloud(FakeClock())
        cloud.removal_status = 1
        status, record, _, _ = self.drill(cloud)
        self.assertEqual(status, 1)
        self.assertIn("was not removed", by_id(record)["incident_opened_and_closed"]["note"])
        self.assertEqual(cloud.writes(), ["remove", "add"])

    def test_a_removal_that_leaves_gate_public_skips_the_wait(self) -> None:
        cloud = FakeCloud(FakeClock())
        cloud.removal_ignored = True
        status, record, _, _ = self.drill(cloud)
        criteria = by_id(record)
        self.assertEqual(status, 1)
        self.assertIn("still public", criteria["incident_opened_and_closed"]["note"])
        self.assertIs(criteria["public_access_restored"]["passed"], False)
        kinds = [call[3] for call in cloud.calls]
        self.assertEqual(kinds[kinds.index(WRITES[0]) + 1 : kinds.index(WRITES[1])], ["get-iam-policy"])
        self.assertEqual(cloud.writes(), ["remove", "add"])

    def test_a_new_revision_or_image_fails_gate_unchanged(self) -> None:
        for change in ("new_revision", "new_image"):
            with self.subTest(change):
                cloud = FakeCloud(FakeClock())
                setattr(cloud, change, True)
                status, record, _, _ = self.drill(cloud)
                criteria = by_id(record)
                self.assertEqual(status, 1)
                self.assertIs(criteria["gate_unchanged"]["passed"], False)
                self.assertTrue(criteria["incident_opened_and_closed"]["passed"])

    def test_a_failed_restore_is_retried_and_then_reported(self) -> None:
        cloud = FakeCloud(FakeClock())
        cloud.fail_restore = 1
        status, record, _, _ = self.drill(cloud)
        self.assertEqual(status, 0)
        self.assertEqual(len(record["observations"]["window"]["restore"]["attempts"]), 2)
        self.assertIn(incident_drill.RESTORE_PAUSE_SECONDS, cloud.clock.slept)
        stuck = FakeCloud(FakeClock())
        stuck.fail_restore = incident_drill.RESTORE_ATTEMPTS
        status, record, text, errors = self.drill(stuck)
        criteria = by_id(record)
        self.assertEqual(status, 1)
        self.assertIs(criteria["public_access_restored"]["passed"], False)
        self.assertEqual(criteria["public_access_restored"]["measured"]["after"], False)
        self.assertIn("could not be restored", criteria["incident_opened_and_closed"]["note"])
        self.assertIn("gate stays closed to the public until this command is run", errors)
        self.assertIn("add-iam-policy-binding csci599-a4-gate --member=allUsers", errors)
        self.assertEqual(stuck.writes().count("add"), incident_drill.RESTORE_ATTEMPTS)
        self.assertNotIn(AT, text)

    def test_no_failure_is_induced_when_a_precondition_fails(self) -> None:
        def open_incident(cloud: FakeCloud) -> None:
            cloud.earlier = [alert("OPEN", START - timedelta(hours=1))]

        def no_channel(cloud: FakeCloud) -> None:
            cloud.policies = [policy_item(channels=0)]

        def api_disabled(cloud: FakeCloud) -> None:
            cloud.uptime_answer = Outcome(1, "", DISABLED)

        def gate_unread(cloud: FakeCloud) -> None:
            cloud.describe_answer = Outcome(1, "", "ERROR: NOT_FOUND: project 424242424242 has no such service")

        def not_public(cloud: FakeCloud) -> None:
            cloud.public = False

        def policy_unread(cloud: FakeCloud) -> None:
            cloud.policy_answer = Outcome(1, "", "ERROR: [owner" + AT + "example.invalid] PERMISSION_DENIED")

        for prepare, reason in (
            (open_incident, "open already"),
            (no_channel, "alert_policy_with_channel did not pass"),
            (api_disabled, "uptime_check_defined did not pass"),
            (gate_unread, "revisions and image could not be read"),
            (not_public, "gate is not public"),
            (policy_unread, "IAM policy could not be read"),
        ):
            with self.subTest(reason):
                cloud = FakeCloud(FakeClock())
                prepare(cloud)
                status, record, text, _ = self.drill(cloud)
                criteria = by_id(record)
                self.assertEqual(status, 1)
                self.assertEqual(cloud.writes(), [])
                self.assertIsNone(criteria["incident_opened_and_closed"]["passed"])
                self.assertIsNone(criteria["public_access_restored"]["passed"])
                self.assertIn(reason, criteria["incident_opened_and_closed"]["note"])
                self.assertFalse(record["complete"])
                self.assertNotIn("424242424242", text)
                self.assertNotIn(AT, text)


class StructuredLogTests(unittest.TestCase):
    """Criterion 7, structured_logs: severity set and the release-candidate build id in jsonPayload, 3 of 3 services."""

    WINDOW: ClassVar[dict[str, str]] = {
        "start": iso(START),
        "end": iso(START + timedelta(hours=1)),
        "starts_at": "the drill's start",
    }

    def logs(self, **entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """The read logs per service; a service named in entries gets those entries, every other one a good entry."""
        rows = {service: [log_entry(service)] for service in names.SERVICES}
        for image, listed in entries.items():
            rows[f"{names.PREFIX}-{image}"] = listed
        return {
            service: {"rows": [incident_drill.log_row(entry) for entry in listed], "error": None}
            for service, listed in rows.items()
        }

    def criterion(self, logs: dict[str, dict[str, Any]], expected: dict[str, str] | None = None) -> Criterion:
        wanted = expected if expected is not None else incident_drill.parse_build_ids([BUILD])
        return incident_drill.logs_criterion(logs, wanted, self.WINDOW)

    def test_the_read_is_value_free_and_filtered_to_one_service_and_the_window(self) -> None:
        argv = incident_drill.read_logs(PROJECT, names.COUNTERPARTY, "<t-start>", "<t-end>")
        self.assertEqual(argv[:3], ("gcloud", "logging", "read"))
        query = argv[3]
        for part in (
            'resource.type="cloud_run_revision"',
            f'resource.labels.service_name="{names.COUNTERPARTY}"',
            "jsonPayload.build_id:*",
            'timestamp>="<t-start>"',
            'timestamp<="<t-end>"',
        ):
            self.assertIn(part, query)
        self.assertIn(f"--project={PROJECT}", argv)
        fields = argv[-1].removeprefix("--format=json(").removesuffix(")").split(",")
        self.assertEqual(
            fields,
            [
                "severity",
                "timestamp",
                "resource.labels.service_name",
                "resource.labels.revision_name",
                "jsonPayload.build_id",
                "jsonPayload.service",
            ],
        )
        for value in ("message", "textPayload", "jsonPayload,", "jsonPayload)"):
            self.assertNotIn(value, argv[-1])
        with self.assertRaises(ValueError):
            incident_drill.read_logs(PROJECT, "csci599-a4-billing", "<t-start>", "<t-end>")

    def test_one_matching_entry_per_service_passes(self) -> None:
        criterion = self.criterion(self.logs())
        self.assertIs(criterion.passed, True, criterion.measured)
        desk = criterion.measured["services"]["desk"]
        self.assertEqual(desk["build_ids_seen"], [BUILD])
        self.assertEqual(desk["service_fields_seen"], ["desk"])
        self.assertEqual(desk["revisions_seen"], [f"{names.DESK}-00007-abc"])

    def test_an_entry_without_a_severity_or_with_default_does_not_count(self) -> None:
        for severity in (None, "DEFAULT", ""):
            with self.subTest(severity=severity):
                criterion = self.criterion(self.logs(gate=[log_entry(names.GATE, severity)]))
                self.assertIs(criterion.passed, False)
                self.assertIn("gate", str(criterion.note))
                self.assertEqual(criterion.measured["services"]["gate"]["entries_read"], 1)

    def test_another_build_or_another_service_does_not_count(self) -> None:
        criterion = self.criterion(self.logs(desk=[log_entry(names.DESK, build_id=OLD_BUILD)]))
        self.assertIs(criterion.passed, False)
        self.assertEqual(criterion.measured["services"]["desk"]["build_ids_seen"], [OLD_BUILD])
        foreign = self.criterion(self.logs(counterparty=[log_entry(names.GATE)]))
        self.assertIs(foreign.passed, False)
        self.assertEqual(foreign.measured["services"]["counterparty"]["entries_read"], 0)
        self.assertIn("counterparty", str(foreign.note))

    def test_a_service_without_entries_fails_and_one_unread_is_not_measured(self) -> None:
        self.assertIs(self.criterion(self.logs(counterparty=[])).passed, False)
        logs = self.logs()
        logs[names.GATE] = {"rows": [], "error": "exit status 1: PERMISSION_DENIED"}
        unread = self.criterion(logs)
        self.assertIsNone(unread.passed)
        self.assertIn("gate", str(unread.note))

    def test_without_an_expected_build_id_the_entries_are_reported_and_not_measured(self) -> None:
        criterion = self.criterion(self.logs(), {})
        self.assertIsNone(criterion.passed)
        self.assertIn("--build-id", str(criterion.note))
        self.assertEqual(criterion.measured["services"]["gate"]["build_ids_seen"], [BUILD])

    def test_build_ids_for_all_services_or_per_image(self) -> None:
        self.assertEqual(incident_drill.parse_build_ids([BUILD]), {"desk": BUILD, "gate": BUILD, "counterparty": BUILD})
        per_image = incident_drill.parse_build_ids(["desk=" + BUILD, "gate=" + OLD_BUILD, "counterparty=" + BUILD])
        self.assertEqual(per_image["gate"], OLD_BUILD)
        self.assertIs(
            self.criterion(self.logs(gate=[log_entry(names.GATE, build_id=OLD_BUILD)]), per_image).passed, True
        )
        self.assertEqual(incident_drill.parse_build_ids([]), {})
        for values in (["desk=a b"], ["vendor=" + BUILD], ["desk=" + BUILD, "desk=" + BUILD], [""]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                incident_drill.parse_build_ids(values)

    def test_the_log_window_can_start_earlier_within_a_day(self) -> None:
        now = START + timedelta(hours=2)
        self.assertEqual(incident_drill.check_log_since("2026-12-05T18:30:00Z", now), START + timedelta(minutes=30))
        self.assertEqual(
            incident_drill.check_log_since("2026-12-05T10:30:00-08:00", now), START + timedelta(minutes=30)
        )
        for text in ("2026-12-05T18:30:00", "2026-12-03T18:00:00Z", "2026-12-05T21:00:00Z", "soon"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                incident_drill.check_log_since(text, now)

    def test_a_drill_with_log_since_reads_from_then_and_keeps_no_message(self) -> None:
        clock = FakeClock()
        clock.now = START + timedelta(hours=1)
        cloud = FakeCloud(clock)
        status, record, text, _ = DrillTests().drill(cloud, "--log-since", iso(START))
        criteria = by_id(record)
        self.assertEqual(status, 0, criteria)
        window = criteria["structured_logs"]["measured"]["window"]
        self.assertEqual((window["start"], window["starts_at"]), (iso(START), "--log-since"))
        reads = [call for call in cloud.calls if call[:3] == ("gcloud", "logging", "read")]
        self.assertEqual(len(reads), 3)
        self.assertTrue(all(f'timestamp>="{iso(START)}"' in call[3] for call in reads))
        self.assertNotIn(LOG_MESSAGE, text)
        self.assertNotIn(PROJECT, text)

    def test_a_drill_whose_logs_are_unstructured_fails_only_that_criterion(self) -> None:
        cloud = FakeCloud(FakeClock())
        cloud.logs = {service: [] for service in names.SERVICES}
        status, record, _, _ = DrillTests().drill(cloud)
        criteria = by_id(record)
        self.assertEqual(status, 1)
        self.assertIs(criteria["structured_logs"]["passed"], False)
        self.assertTrue(all(criteria[name]["passed"] for name in criteria if name != "structured_logs"))
        unread = FakeCloud(FakeClock())
        unread.log_answer = Outcome(1, "", "ERROR: PERMISSION_DENIED on project 424242424242")
        status, record, text, _ = DrillTests().drill(unread)
        self.assertEqual(status, 1)
        self.assertIsNone(by_id(record)["structured_logs"]["passed"])
        self.assertFalse(record["complete"])
        self.assertNotIn("424242424242", text)


class UsageTests(unittest.TestCase):
    def test_bad_arguments_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            existing = Path(folder) / "exists.json"
            existing.write_text("{}", encoding="ascii")
            for arguments in (
                ["--project", PROJECT, "--live"],
                ["--project", PROJECT, "--live", "--out", str(existing)],
                ["--project", PROJECT, "--out", str(Path(folder) / "new.json")],
                ["--project", "Not_A_Project"],
                ["--project", PROJECT, "--region", "central"],
                ["--project", PROJECT, "--open-timeout", "0"],
                ["--project", PROJECT, "--close-timeout", "-5"],
                ["--project", PROJECT, "--close-timeout", "soon"],
                ["--project", PROJECT, "--build-id", "has space"],
                ["--project", PROJECT, "--build-id", "billing=" + BUILD],
                ["--project", PROJECT, "--build-id", BUILD, "--build-id", "gate=" + BUILD],
                ["--project", PROJECT, "--log-since", "yesterday"],
                ["--project", PROJECT, "--log-since", "2026-12-05T18:00:00"],
            ):
                cloud = FakeCloud(FakeClock())
                with self.subTest(arguments=arguments), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as raised:
                        incident_drill.main(arguments, live=Live(PROJECT, cloud))
                    self.assertEqual(raised.exception.code, 2)
                    self.assertEqual(cloud.calls, [])


class BoundaryTests(unittest.TestCase):
    def test_the_module_imports_nothing_under_src_and_says_who_starts_it(self) -> None:
        source = (ASSIGNMENT_ROOT / "evals" / "release" / "incident_drill.py").read_text(encoding="ascii")
        imported: set[str] = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        src_packages = {path.name for path in (ASSIGNMENT_ROOT / "src").iterdir() if path.is_dir()}
        self.assertEqual(imported & src_packages, set())
        self.assertLessEqual(imported - set(sys.stdlib_module_names), {"deploy"})
        doc = " ".join(str(incident_drill.__doc__).split())
        for phrase in (
            "changes the shared deployment",
            "is the owner's to start",
            "imports no src/ module",
            "out of scope",
            "synthetic monitors, including uptime checks",
            "gate stays closed to the public until the command printed on standard error is run",
            "while no case is running",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, doc)


if __name__ == "__main__":
    unittest.main()
