"""Tests of the request-log reader with the T-MEM-14 judge (evals/release/instances.py) and of the T-DEP-07 redeploy
drill (evals/release/redeploy_drill.py), offline. Standard library only.

Every gcloud command goes to a recording fake runner, a test double that answers like Cloud Run, the migration job
and Cloud Logging would; the instance ids, revisions, times, hashes and the project id are synthetic. Nothing here is
evidence of a live run: the drill and the storyboard runs on the release candidate keep their own evidence (ADR 0040,
item 5).

Checks: T-MEM-14, T-DEP-07
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import db_report  # noqa: E402
from deploy.cloud import commands, names  # noqa: E402
from deploy.cloud.live_record import Live  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from evals.release import instances, redeploy_drill  # noqa: E402

PROJECT = "csci599-a4-tests"
SUFFIX = "m10-beat9-a1"
T0 = datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC)
CASE = uuid.UUID("0b6f3c1e-5d0a-4c1e-9a51-7f2d3c4b5a61")
FACT = uuid.UUID("2d8b5e30-7f2c-4e30-9c73-91f5e6d7c8b3")


def at(seconds: float) -> str:
    return (T0 + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def row(service: str, revision: str, instance: str, seconds: float, path: str = "/") -> dict[str, Any]:
    return {"time": at(seconds), "service": service, "revision": revision, "instance": instance, "path": path}


def journal(*, switch_seconds: float = 100, passed: bool = True) -> dict[str, Any]:
    return {
        "schema": "a4-redeploy-record/1",
        "suffix": SUFFIX,
        "passed": passed,
        "services": [
            {
                "service": service,
                "expected_revision": f"{service}-{SUFFIX}",
                "percent": 100,
                "passed": passed,
                "updated_utc": at(switch_seconds).split(".")[0] + "Z",
            }
            for service in names.SERVICES
        ],
    }


def storyboard_rows() -> list[dict[str, Any]]:
    """Old desk instance before the switch at 100 s; the recall at 300 s on a desk instance first seen at 150 s."""
    rows = [row(names.DESK, f"{names.DESK}-00007-abc", "old-desk-1", 10, "/cases/x")]
    rows += [row(service, f"{service}-{SUFFIX}", f"new-{service}", 150) for service in names.SERVICES]
    rows.append(row(names.DESK, f"{names.DESK}-{SUFFIX}", f"new-{names.DESK}", 300, "/cases/x/recall"))
    return rows


class RequestRowTests(unittest.TestCase):
    def test_rows_keep_the_path_only_and_sort_by_time(self) -> None:
        entries = [
            {
                "timestamp": "2026-12-07T10:00:05.5Z",
                "resource": {"labels": {"service_name": names.DESK, "revision_name": f"{names.DESK}-r2"}},
                "labels": {"instanceId": "inst-b"},
                "httpRequest": {
                    "requestMethod": "GET",
                    "status": 200,
                    "requestUrl": "https://desk-x7y8.a.run.app/cases/1?form=secret-value",
                },
            },
            {
                "timestamp": "2026-12-07T10:00:01Z",
                "resource": {"labels": {"service_name": names.GATE, "revision_name": f"{names.GATE}-r1"}},
                "labels": {"instanceId": "inst-a"},
                "httpRequest": {"requestUrl": "https://gate-x7y8.a.run.app/health"},
            },
        ]
        rows = instances.request_rows(entries)
        self.assertEqual([r["instance"] for r in rows], ["inst-a", "inst-b"])
        self.assertEqual(rows[1]["path"], "/cases/1")
        text = json.dumps(rows)
        self.assertNotIn("run.app", text)
        self.assertNotIn("secret-value", text)

    def test_the_query_reads_the_request_log_of_named_services_in_a_window(self) -> None:
        argv = instances.request_logs(PROJECT, [names.DESK], T0, T0 + timedelta(minutes=5))
        self.assertEqual(argv[:3], ("gcloud", "logging", "read"))
        self.assertIn('resource.labels.service_name="csci599-a4-desk"', argv[3])
        self.assertIn("run.googleapis.com%2Frequests", argv[3])
        self.assertNotIn("textPayload", argv[-1])
        with self.assertRaises(ValueError):
            instances.request_logs(PROJECT, [names.DESK], T0, T0)
        with self.assertRaises(ValueError):
            instances.request_logs(PROJECT, ["another-service"], T0, T0 + timedelta(minutes=1))


class Mem14Tests(unittest.TestCase):
    def judge(self, rows: list[dict[str, Any]], record: dict[str, Any] | None = None) -> dict[str, Any]:
        criteria = instances.judge_mem14(
            rows, record or journal(), (T0 + timedelta(seconds=290), T0 + timedelta(seconds=310)), "/cases/"
        )
        return {criterion.id: criterion for criterion in criteria}

    def test_a_clean_beat_passes_every_clause(self) -> None:
        found = self.judge(storyboard_rows())
        for criterion in found.values():
            self.assertTrue(criterion.passed, (criterion.id, criterion.measured, criterion.note))

    def test_a_recall_on_the_old_instance_or_a_late_old_request_fails(self) -> None:
        on_old = [*storyboard_rows()[:-1], row(names.DESK, f"{names.DESK}-{SUFFIX}", "old-desk-1", 300, "/cases/r")]
        self.assertFalse(self.judge(on_old)["recall_on_new_instance"].passed)
        late = [*storyboard_rows(), row(names.GATE, f"{names.GATE}-00007-abc", "old-gate", 200)]
        found = self.judge(late)["no_request_to_an_old_revision"]
        self.assertFalse(found.passed)
        self.assertEqual(found.measured["n"], 1)

    def test_an_in_flight_request_at_the_switch_second_is_not_late(self) -> None:
        rows = [*storyboard_rows(), row(names.GATE, f"{names.GATE}-00007-abc", "old-gate", 100.5)]
        self.assertTrue(self.judge(rows)["no_request_to_an_old_revision"].passed)

    def test_without_an_old_desk_request_the_first_seen_clause_is_unmeasured(self) -> None:
        self.assertIsNone(self.judge(storyboard_rows()[1:])["recall_on_new_instance"].passed)

    def test_a_switch_after_the_recall_fails_the_revision_clause(self) -> None:
        self.assertFalse(
            self.judge(storyboard_rows(), journal(switch_seconds=295))["new_revisions_before_recall"].passed
        )


class FakeCloud:
    """A recording test double: probe reads by execution, revision-suffix updates and request logs."""

    def __init__(self, after_hash: str = "a" * 64) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.executions = 0
        self.serving = {service: f"{service}-00007-abc" for service in names.SERVICES}
        self.after_hash = after_hash

    def report(self, execution: str) -> dict[str, Any]:
        digest = "a" * 64 if execution.endswith("-1") else self.after_hash
        probes = [{"kind": "parked_case", "id": str(CASE), "found": True, "tables": [], "sha256": digest}]
        return {"record": db_report.RECORD, "ok": True, "mode": "probes", "probes": probes}

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        a = tuple(argv)
        self.calls.append(a)
        joined = " ".join(a)
        if a[:3] == ("gcloud", "projects", "describe"):
            return Outcome(0, "424242424242\n", "")
        if a[:4] == ("gcloud", "run", "jobs", "execute"):
            self.executions += 1
            return Outcome(0, f"{names.MIGRATE}-{self.executions}\n", "")
        if a[:3] == ("gcloud", "logging", "read") and "cloud_run_job" in joined:
            execution = next(f"{names.MIGRATE}-{n}" for n in (1, 2) if f'"{names.MIGRATE}-{n}"' in joined)
            return Outcome(0, json.dumps([{"jsonPayload": self.report(execution)}]), "")
        if a[:3] == ("gcloud", "logging", "read"):
            return Outcome(0, "[]", "")
        if a[:4] == ("gcloud", "run", "services", "update"):
            suffix = next(p for p in a if p.startswith("--revision-suffix=")).split("=", 1)[1]
            self.serving[a[4]] = commands.revision_name(a[4], suffix)
            return Outcome(0, "", "")
        if a[:4] == ("gcloud", "run", "services", "describe"):
            name = self.serving[a[4]]
            status: dict[str, Any] = {"traffic": [{"percent": 100, "latestRevision": True}]}
            status |= {"latestCreatedRevisionName": name, "latestReadyRevisionName": name}
            return Outcome(0, json.dumps({"status": status}), "")
        return Outcome(2, "", "unexpected command")


def probe_read(execution: str, digest: str) -> dict[str, Any]:
    probes = [{"kind": "parked_case", "id": str(CASE), "found": True, "sha256": digest}]
    return {"execution": execution, "report": {"ok": True, "mode": "probes", "probes": probes}}


class DrillTests(unittest.TestCase):
    def test_without_the_probe_writers_files_the_drill_is_incomplete(self) -> None:
        criteria = redeploy_drill.judge(probe_read("e1", "a" * 64), journal(), probe_read("e2", "a" * 64))
        found = {criterion.id: criterion.passed for criterion in criteria}
        self.assertEqual(
            found,
            {
                "new_revisions": True,
                "probes_equal": True,
                "read_back_on_new_revisions": None,
                "complete_no_resends": None,
            },
        )

    def test_with_read_back_and_completion_a_clean_drill_passes(self) -> None:
        rows = [row(names.DESK, f"{names.DESK}-{SUFFIX}", "new-desk", 200, f"/cases/{CASE}")]
        read_back = {
            "reads": [
                {"kind": "parked_case", "probe": str(CASE), "service": names.DESK, "time": at(200), "shown": True}
            ]
        }
        completion = {"cases": [{"kind": "parked_case", "probe": str(CASE), "completed": True}], "resends": 0}
        criteria = redeploy_drill.judge(
            probe_read("e1", "a" * 64),
            journal(),
            probe_read("e2", "a" * 64),
            rows=rows,
            read_back=read_back,
            completion=completion,
        )
        self.assertTrue(all(criterion.passed for criterion in criteria), [c.as_json() for c in criteria])
        old_rows = [row(names.DESK, f"{names.DESK}-00007-abc", "old-desk", 200, f"/cases/{CASE}")]
        resent = completion | {"resends": 1}
        failing = redeploy_drill.judge(
            probe_read("e1", "a" * 64),
            journal(),
            probe_read("e2", "a" * 64),
            rows=old_rows,
            read_back=read_back,
            completion=resent,
        )
        found = {criterion.id: criterion.passed for criterion in failing}
        self.assertFalse(found["read_back_on_new_revisions"])
        self.assertFalse(found["complete_no_resends"])

    def test_a_changed_hash_or_a_failed_redeploy_fails(self) -> None:
        changed = redeploy_drill.judge(probe_read("e1", "a" * 64), journal(), probe_read("e2", "b" * 64))
        self.assertFalse({c.id: c.passed for c in changed}["probes_equal"])
        failed = redeploy_drill.judge(probe_read("e1", "a" * 64), journal(passed=False), probe_read("e2", "a" * 64))
        self.assertFalse({c.id: c.passed for c in failed}["new_revisions"])

    def test_a_dry_run_prints_the_plan_and_runs_nothing(self) -> None:
        cloud = FakeCloud()
        out = io.StringIO()
        arguments = ["--project", PROJECT, "--suffix", SUFFIX, "--probe", f"parked_case:{CASE}"]
        with contextlib.redirect_stdout(out):
            status = redeploy_drill.main(arguments, live=Live(PROJECT, cloud))
        self.assertEqual(status, 0)
        self.assertEqual(cloud.calls, [])
        self.assertIn(f"--revision-suffix={SUFFIX}", out.getvalue())

    def test_a_live_drill_reads_redeploys_reads_and_writes_an_incomplete_result(self) -> None:
        cloud = FakeCloud()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "drill.json"
            arguments = [
                "--project",
                PROJECT,
                "--suffix",
                SUFFIX,
                "--probe",
                f"memory_fact:{FACT}",
                "--live",
                "--out",
                str(path),
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                status = redeploy_drill.main(arguments, live=Live(PROJECT, cloud), sleep=lambda _s: None)
            text = path.read_text(encoding="ascii")
        record = json.loads(text)
        self.assertEqual(status, 1)
        self.assertFalse(record["complete"])
        self.assertNotIn(PROJECT, text)
        verbs = [call[3] for call in cloud.calls if call[:2] == ("gcloud", "run")]
        self.assertEqual(verbs, ["execute"] + ["describe", "update", "describe"] * 3 + ["execute"])
        found = {criterion["id"]: criterion["passed"] for criterion in record["criteria"]}
        self.assertTrue(found["new_revisions"])
        self.assertTrue(found["probes_equal"])


if __name__ == "__main__":
    unittest.main()
