"""Tests of the redeploy with an explicit revision suffix (deploy/cloud/redeploy.py and commands.redeploy_service).

Standard library only. Every command goes to a recording fake runner, a test double that answers like gcloud would;
nothing here is evidence of a live run. The project id is synthetic. The live drills that use the redeploy (T-DEP-07,
T-MEM-14) keep their own evidence (ADR 0040, item 5).

Checks: T-DEP-07, T-MEM-14
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy.cloud import commands, names, redeploy  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402

PROJECT = "csci599-a4-tests"
SUFFIX = "m10-beat9-a1"
OLD = {service: f"{service}-00007-abc" for service in names.SERVICES}


def traffic(revision: str, *, latest: bool = True, percent: int = 100) -> str:
    entry: dict[str, object] = {"percent": percent, "url": "https://tag---example.invalid"}
    if latest:
        entry["latestRevision"] = True
    else:
        entry["revisionName"] = revision
    return json.dumps(
        {
            "status": {
                "traffic": [entry],
                "latestCreatedRevisionName": revision,
                "latestReadyRevisionName": revision,
            }
        }
    )


class FakeRunner:
    """A recording test double: the update of a service makes <service>-<suffix> its latest ready revision."""

    def __init__(self, *, fail_update: str | None = None, stuck: str | None = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.serving = dict(OLD)
        self.fail_update = fail_update
        self.stuck = stuck

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        a = tuple(argv)
        self.calls.append(a)
        service = a[4]
        if a[:4] == ("gcloud", "run", "services", "update"):
            if service == self.fail_update:
                return Outcome(1, "", "ERROR: denied")
            suffix = next(part for part in a if part.startswith("--revision-suffix=")).split("=", 1)[1]
            if service != self.stuck:
                self.serving[service] = commands.revision_name(service, suffix)
            return Outcome(0, "", "")
        if a[:4] == ("gcloud", "run", "services", "describe"):
            return Outcome(0, traffic(self.serving[service]), "")
        return Outcome(2, "", "unexpected command")


class RevisionSuffixTests(unittest.TestCase):
    def test_the_update_names_the_suffix_region_and_project_and_nothing_else(self) -> None:
        argv = commands.redeploy_service(PROJECT, names.DESK, SUFFIX)
        self.assertEqual(argv[:5], ("gcloud", "run", "services", "update", names.DESK))
        self.assertIn(f"--revision-suffix={SUFFIX}", argv)
        self.assertIn(f"--region={names.REGION}", argv)
        self.assertIn(f"--project={PROJECT}", argv)
        self.assertEqual(len(argv), 8)
        self.assertFalse(
            any(part.startswith(("--image", "--set-env", "--update-env", "--set-secrets")) for part in argv)
        )

    def test_an_invalid_suffix_is_refused(self) -> None:
        for suffix in ("", "Upper", "-lead", "trail-", "under_score", "dot.ted", "x" * 60):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                commands.redeploy_service(PROJECT, names.COUNTERPARTY, suffix)

    def test_the_longest_service_name_bounds_the_suffix(self) -> None:
        room = commands.REVISION_NAME_LIMIT - len(names.COUNTERPARTY) - 1
        commands.check_revision_suffix(names.COUNTERPARTY, "a" * room)
        with self.assertRaises(ValueError):
            commands.check_revision_suffix(names.COUNTERPARTY, "a" * (room + 1))

    def test_the_existing_deploy_command_is_unchanged(self) -> None:
        argv = commands.deploy_service(PROJECT, names.DESK, commit="0" * 40)
        self.assertFalse(any(part.startswith("--revision-suffix") for part in argv))


class RedeployTests(unittest.TestCase):
    def test_every_service_moves_to_its_suffixed_revision_in_order(self) -> None:
        runner = FakeRunner()
        record = redeploy.redeploy(runner, PROJECT, SUFFIX)
        self.assertTrue(record["passed"])
        self.assertEqual([entry["service"] for entry in record["services"]], list(redeploy.ORDER))
        self.assertEqual(redeploy.ORDER[-1], names.DESK)
        updates = [call[4] for call in runner.calls if call[3] == "update"]
        self.assertEqual(updates, list(redeploy.ORDER))
        for entry in record["services"]:
            self.assertEqual(entry["after"]["serving"], f"{entry['service']}-{SUFFIX}")
            self.assertEqual(entry["before"]["serving"], OLD[entry["service"]])
            self.assertEqual(entry["percent"], 100)
            self.assertTrue(entry["updated_utc"].endswith("Z"))

    def test_no_url_is_kept_from_the_traffic(self) -> None:
        record = redeploy.redeploy(FakeRunner(), PROJECT, SUFFIX)
        self.assertNotIn("example.invalid", json.dumps(record))

    def test_a_service_that_keeps_its_old_revision_fails(self) -> None:
        record = redeploy.redeploy(FakeRunner(stuck=names.GATE), PROJECT, SUFFIX)
        self.assertFalse(record["passed"])
        failed = [entry["service"] for entry in record["services"] if not entry["passed"]]
        self.assertEqual(failed, [names.GATE])

    def test_a_failed_update_stops_the_run_and_lists_the_rest_as_not_run(self) -> None:
        runner = FakeRunner(fail_update=names.GATE)
        record = redeploy.redeploy(runner, PROJECT, SUFFIX)
        self.assertFalse(record["passed"])
        by_service = {entry["service"]: entry for entry in record["services"]}
        self.assertTrue(by_service[names.COUNTERPARTY]["passed"])
        self.assertIn("exited 1", by_service[names.GATE]["reason"])
        self.assertIn("not run", by_service[names.DESK]["reason"])
        self.assertNotIn(names.DESK, [call[4] for call in runner.calls if call[3] == "update"])

    def test_one_named_service_is_redeployed_alone(self) -> None:
        runner = FakeRunner()
        record = redeploy.redeploy(runner, PROJECT, SUFFIX, [names.DESK])
        self.assertEqual([entry["service"] for entry in record["services"]], [names.DESK])

    def test_traffic_to_a_named_revision_at_100_percent_passes(self) -> None:
        after = redeploy.traffic_view(json.loads(traffic(f"{names.GATE}-{SUFFIX}", latest=False)))
        self.assertTrue(redeploy.judge(names.GATE, SUFFIX, after)["passed"])
        split = redeploy.traffic_view(json.loads(traffic(f"{names.GATE}-{SUFFIX}", latest=False, percent=50)))
        self.assertFalse(redeploy.judge(names.GATE, SUFFIX, split)["passed"])


class MainTests(unittest.TestCase):
    def test_a_dry_run_prints_the_commands_and_runs_nothing(self) -> None:
        runner = FakeRunner()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = redeploy.main(["--project", PROJECT, "--suffix", SUFFIX], runner=runner)
        self.assertEqual(status, 0)
        self.assertEqual(runner.calls, [])
        self.assertEqual(len(out.getvalue().splitlines()), 3)

    def test_a_live_run_writes_a_record_without_the_project_id(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "record.json"
            with contextlib.redirect_stdout(io.StringIO()):
                status = redeploy.main(
                    ["--project", PROJECT, "--suffix", SUFFIX, "--live", "--record", str(path)], runner=FakeRunner()
                )
            self.assertEqual(status, 0)
            text = path.read_text(encoding="ascii")
            self.assertNotIn(PROJECT, text)
            self.assertEqual(json.loads(text)["schema"], redeploy.SCHEMA)

    def test_a_bad_suffix_or_a_record_without_live_is_a_usage_error(self) -> None:
        for arguments in (
            ["--project", PROJECT, "--suffix", "Bad_Suffix"],
            ["--project", PROJECT, "--suffix", SUFFIX, "--record", "x.json"],
        ):
            with self.subTest(arguments=arguments), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    redeploy.main(arguments, runner=FakeRunner())
                self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
