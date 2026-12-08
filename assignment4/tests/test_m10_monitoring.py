"""Tests of monitoring as code (deploy/cloud/monitoring.py, deploy/monitoring/) and of the teardown, leftover survey
and inventory that know its resources, offline. Standard library only.

Every gcloud command goes to a recording fake runner, a test double that keeps uptime checks and alert policies in
memory like Cloud Monitoring would; nothing here is evidence of a live run. The project id, the service URL, the
check and policy ids and the notification channel id are synthetic. The live part of T-DEP-04 (an incident opened by
an induced failure and closed on recovery, structured logs) keeps its own evidence (ADR 0040, item 5).

Checks: T-DEP-04, T-DEP-13
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(ASSIGNMENT_ROOT / "tests"))

import test_deploy_live_cloud as cloud_tests  # noqa: E402

from deploy.cloud import leftovers, live_inventory, monitoring, names, teardown  # noqa: E402
from deploy.cloud.live_record import Live  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402

PROJECT = "csci599-a4-tests"
HOST = "csci599-a4-gate-x7y8z9-uc.a.run.app"
CHANNEL = "4242424242"
DISABLED = (
    "ERROR: (gcloud.monitoring.uptime.list-configs) PERMISSION_DENIED: Cloud Monitoring API has not been used in "
    "project 1 before or it is disabled.\n  reason: SERVICE_DISABLED"
)


def write_json(folder: Path, name: str, value: Any) -> Path:
    path = folder / name
    path.write_text(json.dumps(value), encoding="ascii")
    return path


class FakeMonitoring:
    """A recording test double for gcloud: the service URL, then uptime checks and alert policies kept in memory."""

    def __init__(self, *, disabled: bool = False, checks: list[dict[str, Any]] | None = None) -> None:
        self.disabled = disabled
        self.calls: list[tuple[str, ...]] = []
        self.checks: list[dict[str, Any]] = list(checks or [])
        self.policies: list[dict[str, Any]] = []
        self.next_policy = 7001

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        a = tuple(argv)
        self.calls.append(a)
        if "--format=value(status.url)" in a:
            return Outcome(0, f"https://{HOST}\n", "")
        if a[:2] != ("gcloud", "monitoring"):
            return Outcome(0, "", "")
        if self.disabled:
            return Outcome(1, "", DISABLED)
        kind, verb = a[2], a[3]
        if (kind, verb) == ("uptime", "list-configs"):
            return Outcome(0, json.dumps(self.checks), "")
        if (kind, verb) == ("policies", "list"):
            return Outcome(0, json.dumps(self.policies), "")
        if (kind, verb) == ("uptime", "create"):
            check_id = f"{a[4]}-AbC123"
            self.checks.append(
                {
                    "name": f"projects/{PROJECT}/uptimeCheckConfigs/{check_id}",
                    "displayName": a[4],
                    "period": "900s",
                    "userLabels": dict(names.LABELS),
                    "monitoredResource": {"type": "uptime_url"},
                    "httpCheck": {"path": "/health", "port": 443, "useSsl": True},
                }
            )
            return Outcome(0, f"projects/{PROJECT}/uptimeCheckConfigs/{check_id}\n", "")
        if (kind, verb) == ("policies", "create"):
            policy = json.loads(next(part for part in a if part.startswith("--policy=")).split("=", 1)[1])
            channel = next(part for part in a if part.startswith("--notification-channels=")).split("=", 1)[1]
            policy["name"] = f"projects/{PROJECT}/alertPolicies/{self.next_policy}"
            policy["notificationChannels"] = [f"projects/{PROJECT}/notificationChannels/{channel}"]
            self.next_policy += 1
            self.policies.append(policy)
            return Outcome(0, policy["name"] + "\n", "")
        if verb == "delete":
            pool = self.checks if kind == "uptime" else self.policies
            pool[:] = [item for item in pool if monitoring.last_segment(item["name"]) != a[4]]
            return Outcome(0, "", "")
        return Outcome(2, "", "unexpected command")


class DefinitionTests(unittest.TestCase):
    def test_the_definition_files_keep_every_rule(self) -> None:
        check = monitoring.load_uptime_check()
        policy = monitoring.load_alert_policy(check=check)
        self.assertEqual(check["service"], names.GATE)
        self.assertEqual(check["path"], names.HEALTH_PATH)
        self.assertGreaterEqual(len(check["regions"]), monitoring.MIN_REGIONS)
        self.assertEqual(policy["userLabels"], names.LABELS)
        self.assertNotIn("notificationChannels", policy)

    def test_no_definition_holds_a_contact_detail_a_host_or_a_project_id(self) -> None:
        for path in sorted(monitoring.DEFINITIONS.iterdir()):
            with self.subTest(file=path.name):
                text = path.read_text(encoding="ascii")
                self.assertEqual(monitoring.contact_details(text), [])
                self.assertNotIn("run.app", text)
                self.assertNotIn("projects/", text)
        self.assertEqual(monitoring.contact_details("call +1 (213) 555-0100"), ["a phone number"])
        self.assertEqual(monitoring.contact_details("write to clerk" + "@" + "example.invalid"), ["an email address"])

    def test_a_check_that_breaks_a_rule_is_refused(self) -> None:
        good = json.loads(monitoring.UPTIME_FILE.read_text(encoding="ascii"))
        changes = {
            "the private service": {"service": names.COUNTERPARTY},
            "a period gcloud does not offer": {"period_minutes": 7},
            "two regions": {"regions": ["usa-iowa", "usa-oregon"]},
            "no label": {"user_labels": {}},
            "another path": {"path": "/healthz"},
            "plain HTTP": {"protocol": "http"},
            "an unquoted JSON path content": {"matcher": good["matcher"] | {"content": "ok"}},
        }
        with tempfile.TemporaryDirectory() as folder:
            for label, change in changes.items():
                with self.subTest(label), self.assertRaises(monitoring.DefinitionError):
                    monitoring.load_uptime_check(write_json(Path(folder), "check.json", good | change))

    def test_a_policy_that_breaks_a_rule_is_refused(self) -> None:
        good: dict[str, Any] = json.loads(monitoring.POLICY_FILE.read_text(encoding="ascii"))
        check = monitoring.load_uptime_check()

        def changed(edit: Any) -> dict[str, Any]:
            policy: dict[str, Any] = copy.deepcopy(good)
            edit(policy)
            return policy

        variants = {
            "a stored channel": changed(lambda p: p.update(notificationChannels=["projects/x/notificationChannels/1"])),
            "no check placeholder": changed(lambda p: p["conditions"][0]["conditionThreshold"].update(filter="x")),
            "a window shorter than the period": changed(
                lambda p: p["conditions"][0]["conditionThreshold"]["aggregations"][0].update(alignmentPeriod="600s")
            ),
            "no closing notice": changed(lambda p: p["alertStrategy"].update(notificationPrompts=["OPENED"])),
            "a contact detail": changed(lambda p: p["documentation"].update(content="page clerk" + "@" + "x.example")),
        }
        with tempfile.TemporaryDirectory() as folder:
            for label, policy in variants.items():
                with self.subTest(label), self.assertRaises(monitoring.DefinitionError):
                    monitoring.load_alert_policy(write_json(Path(folder), "policy.json", policy), check)


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.check = monitoring.load_uptime_check()
        self.policy = monitoring.load_alert_policy(check=self.check)

    def test_the_uptime_check_command_follows_the_definition(self) -> None:
        argv = monitoring.create_uptime_check(PROJECT, self.check, HOST)
        self.assertEqual(argv[:5], ("gcloud", "monitoring", "uptime", "create", "csci599-a4-gate-health"))
        for flag in (
            f"--resource-labels=host={HOST},project_id={PROJECT}",
            "--path=/health",
            "--protocol=https",
            "--period=15",
            "--regions=usa-iowa,usa-oregon,usa-virginia",
            "--matcher-type=matches-json-path",
            "--json-path=$.status",
            '--matcher-content="ok"',
            "--user-labels=app=csci599-a4",
            f"--project={PROJECT}",
        ):
            self.assertIn(flag, argv)

    def test_the_policy_names_the_check_and_takes_the_channel_by_id_only(self) -> None:
        text = monitoring.render_policy(self.policy, "csci599-a4-gate-health-AbC123")
        self.assertNotIn(monitoring.CHECK_ID_PLACEHOLDER, text)
        self.assertIn('metric.label.check_id=\\"csci599-a4-gate-health-AbC123\\"', text)
        argv = monitoring.create_alert_policy(PROJECT, text, CHANNEL)
        self.assertIn(f"--notification-channels={CHANNEL}", argv)
        for channel in (f"projects/{PROJECT}/notificationChannels/1", "owner", ""):
            with self.subTest(channel=channel), self.assertRaises(ValueError):
                monitoring.create_alert_policy(PROJECT, text, channel)

    def test_the_listings_are_value_free(self) -> None:
        for argv in (monitoring.list_uptime_checks(PROJECT), monitoring.list_alert_policies(PROJECT)):
            fmt = argv[-1]
            self.assertTrue(fmt.startswith("--format=json("), fmt)
            self.assertNotIn("monitoredResource.labels", fmt)
            self.assertNotIn("host", fmt)
        view = monitoring.policy_view(
            {"name": "projects/p/alertPolicies/9", "notificationChannels": [f"projects/{PROJECT}/x/{CHANNEL}"]}
        )
        self.assertEqual(view["channels"], 1)
        self.assertNotIn(CHANNEL, json.dumps(view))

    def test_the_disabled_api_is_told_apart_from_another_failure(self) -> None:
        self.assertTrue(monitoring.api_disabled(Outcome(1, "", DISABLED)))
        self.assertFalse(monitoring.api_disabled(Outcome(1, "", "ERROR: PERMISSION_DENIED: caller lacks a role")))
        self.assertFalse(monitoring.api_disabled(Outcome(0, "[]", DISABLED)))


class CreateDeleteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.check = monitoring.load_uptime_check()
        self.policy = monitoring.load_alert_policy(check=self.check)

    def create(self, runner: FakeMonitoring) -> dict[str, Any]:
        return monitoring.create_all(runner, PROJECT, self.check, self.policy, CHANNEL)

    def test_a_fresh_project_gets_one_check_and_one_policy_on_it_with_the_channel(self) -> None:
        runner = FakeMonitoring()
        record = self.create(runner)
        self.assertTrue(record["passed"], record["steps"])
        self.assertEqual([view["display_name"] for view in record["uptime_checks"]], ["csci599-a4-gate-health"])
        self.assertEqual(record["alert_policies"][0]["channels"], 1)
        text = json.dumps(record)
        self.assertNotIn(HOST, text)
        self.assertNotIn(CHANNEL, text)
        self.assertIn(monitoring.HOST_PLACEHOLDER, text)
        creates = [call[2] for call in runner.calls if call[2:4] in (("uptime", "create"), ("policies", "create"))]
        self.assertEqual(creates, ["uptime", "policies"])

    def test_a_second_run_keeps_what_exists(self) -> None:
        runner = FakeMonitoring()
        self.create(runner)
        before = len(runner.calls)
        record = self.create(runner)
        self.assertTrue(record["passed"], record["steps"])
        self.assertFalse(any("create" in call for call in runner.calls[before:]))

    def test_a_kept_policy_on_another_check_fails(self) -> None:
        runner = FakeMonitoring()
        self.create(runner)
        runner.checks[0]["name"] = f"projects/{PROJECT}/uptimeCheckConfigs/csci599-a4-gate-health-Other9"
        record = self.create(runner)
        self.assertFalse(record["passed"])

    def test_without_the_api_nothing_is_created(self) -> None:
        record = self.create(FakeMonitoring(disabled=True))
        self.assertFalse(record["passed"])
        self.assertIn("not enabled", json.dumps(record["steps"]))

    def test_the_deletion_removes_policies_before_checks_and_only_the_deployments(self) -> None:
        stranger = {"name": f"projects/{PROJECT}/uptimeCheckConfigs/other-site-1", "displayName": "other-site"}
        runner = FakeMonitoring(checks=[stranger])
        self.create(runner)
        record = monitoring.delete_all(runner, PROJECT)
        self.assertTrue(record["passed"])
        deletions = [call[2] for call in runner.calls if len(call) > 3 and call[3] == "delete"]
        self.assertEqual(deletions, ["policies", "uptime"])
        self.assertEqual(runner.checks, [stranger])
        self.assertEqual(runner.policies, [])
        disabled = monitoring.delete_all(FakeMonitoring(disabled=True), PROJECT)
        self.assertTrue(disabled["passed"])
        self.assertTrue(all(step["api_disabled"] for step in disabled["steps"]))


class MainTests(unittest.TestCase):
    def test_a_dry_run_prints_the_commands_with_placeholders_and_runs_nothing(self) -> None:
        runner = FakeMonitoring()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = monitoring.main(["--project", PROJECT], runner=runner)
        self.assertEqual(status, 0)
        self.assertEqual(runner.calls, [])
        printed = out.getvalue()
        self.assertIn(monitoring.HOST_PLACEHOLDER, printed)
        self.assertIn(monitoring.CHANNEL_PLACEHOLDER, printed)
        self.assertIn(monitoring.CHECK_ID_PLACEHOLDER, printed)

    def test_a_live_run_writes_a_record_without_project_host_or_channel(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "monitoring.json"
            arguments = ["--project", PROJECT, "--channel", CHANNEL, "--live", "--record", str(path)]
            with contextlib.redirect_stdout(io.StringIO()):
                status = monitoring.main(arguments, runner=FakeMonitoring())
            text = path.read_text(encoding="ascii")
        self.assertEqual(status, 0)
        for value in (PROJECT, HOST, CHANNEL):
            self.assertNotIn(value, text)
        self.assertEqual(json.loads(text)["schema"], monitoring.SCHEMA)

    def test_creating_without_a_channel_or_a_bad_channel_is_a_usage_error(self) -> None:
        for arguments in (
            ["--project", PROJECT, "--live"],
            ["--project", PROJECT, "--channel", "projects/x/notificationChannels/1"],
            ["--project", PROJECT, "--record", "x.json"],
        ):
            with self.subTest(arguments=arguments), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    monitoring.main(arguments, runner=FakeMonitoring())
                self.assertEqual(raised.exception.code, 2)


class TeardownAndSurveyTests(unittest.TestCase):
    def test_the_teardown_deletes_the_monitoring_resources_first(self) -> None:
        plan = teardown.build_plan(PROJECT)
        self.assertIsInstance(plan[0], teardown.DeleteMonitoring)
        runner = FakeMonitoring()
        monitoring.create_all(runner, PROJECT, monitoring.load_uptime_check(), monitoring.load_alert_policy(), CHANNEL)
        start = len(runner.calls)
        with contextlib.redirect_stdout(io.StringIO()):
            teardown.main(["--project", PROJECT, "--live"], runner=runner)
        deletions = [call for call in runner.calls[start:] if "delete" in call]
        self.assertEqual([call[2] for call in deletions[:2]], ["policies", "uptime"])
        self.assertEqual(deletions[2][:4], ("gcloud", "sql", "instances", "delete"))
        self.assertEqual((runner.checks, runner.policies), ([], []))

    def test_a_teardown_without_the_monitoring_api_goes_on(self) -> None:
        runner = FakeMonitoring(disabled=True)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            teardown.main(["--project", PROJECT, "--live"], runner=runner)
        self.assertIn("nothing left (the API is not enabled)", printed.getvalue())
        self.assertTrue(any(call[:4] == ("gcloud", "sql", "instances", "delete") for call in runner.calls))

    def test_the_survey_finds_a_left_check_by_name_and_label(self) -> None:
        runner = FakeMonitoring()
        monitoring.create_all(runner, PROJECT, monitoring.load_uptime_check(), monitoring.load_alert_policy(), CHANNEL)
        rows = {row["type"]: row for row in leftovers.survey(PROJECT, runner)["types"]}
        check_row = rows["Cloud Monitoring uptime check"]
        self.assertEqual(check_row["left_by_name"], ["csci599-a4-gate-health"])
        self.assertEqual(check_row["left_by_label"], ["csci599-a4-gate-health"])
        self.assertEqual(rows["Cloud Monitoring alert policy"]["left_by_name"], ["csci599-a4-gate-health-failing"])
        disabled = {row["type"]: row for row in leftovers.survey(PROJECT, FakeMonitoring(disabled=True))["types"]}
        self.assertTrue(disabled["Cloud Monitoring uptime check"]["listing_ok"])
        self.assertTrue(disabled["Cloud Monitoring uptime check"]["api_disabled"])


class InventoryTests(unittest.TestCase):
    def inventory(self, **overrides: Any) -> dict[str, dict[str, Any]]:
        runner = cloud_tests.FakeGcloud(cloud_tests.inventory_rules(**overrides))
        with tempfile.TemporaryDirectory() as directory:
            record = live_inventory.run(Live(cloud_tests.PROJECT, runner), cloud_tests.deploy_record(Path(directory)))
        return {"record": record, **cloud_tests.by_id(record)}

    def listed(self) -> dict[str, str]:
        check = {
            "name": "projects/p/uptimeCheckConfigs/csci599-a4-gate-health-AbC123",
            "displayName": "csci599-a4-gate-health",
            "userLabels": dict(names.LABELS),
        }
        policy = {
            "name": "projects/p/alertPolicies/7001",
            "displayName": "csci599-a4-gate-health-failing",
            "userLabels": dict(names.LABELS),
        }
        return {
            "monitoring|uptime|list-configs": json.dumps([check]),
            "monitoring|policies|list": json.dumps([policy]),
        }

    def test_the_defined_check_and_policy_count_as_defined(self) -> None:
        found = self.inventory(**self.listed())
        self.assertTrue(found["nothing_undefined"]["passed"])
        self.assertTrue(found["named_and_labelled"]["passed"])
        self.assertTrue(found["record"]["inventory"]["monitoring_api_enabled"])

    def test_a_check_that_deploy_does_not_define_fails(self) -> None:
        stray = json.dumps(
            [{"name": "projects/p/uptimeCheckConfigs/stray-1", "displayName": "stray", "userLabels": {}}]
        )
        found = self.inventory(**(self.listed() | {"monitoring|uptime|list-configs": stray}))
        self.assertFalse(found["nothing_undefined"]["passed"])
        self.assertIn("uptime check stray", found["nothing_undefined"]["measured"]["not_defined"])
        self.assertFalse(found["named_and_labelled"]["passed"])

    def test_the_disabled_api_counts_as_no_monitoring_resource(self) -> None:
        disabled = Outcome(1, "", DISABLED)
        found = self.inventory(**{"monitoring|uptime|list-configs": disabled, "monitoring|policies|list": disabled})
        self.assertTrue(found["nothing_undefined"]["passed"])
        self.assertFalse(found["record"]["inventory"]["monitoring_api_enabled"])

    def test_another_listing_failure_leaves_the_criteria_unmeasured(self) -> None:
        denied = Outcome(1, "", "ERROR: PERMISSION_DENIED: the caller lacks monitoring.uptimeCheckConfigs.list")
        found = self.inventory(**{"monitoring|uptime|list-configs": denied})
        self.assertIsNone(found["nothing_undefined"]["passed"])


if __name__ == "__main__":
    unittest.main()
