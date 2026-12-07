"""Tests of the scale-in drill of T-DEP-05 (evals/release/scale_in_drill.py), offline. Standard library only.

Every gcloud command goes to a recording fake runner, a test double that answers like Cloud Run, the migration job,
Cloud Logging, Cloud Scheduler and Cloud Monitoring would; the clock and the sleep are test doubles too, so the idle
window takes no time. The instance ids, revisions, times, hashes, the project id and the notification channel id are
synthetic. Nothing here is evidence of a live run: the drill on the release candidate keeps its own evidence (ADR
0040, item 5).

Checks: T-DEP-05
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import db_report  # noqa: E402
from deploy.cloud import monitoring, names  # noqa: E402
from deploy.cloud.live_record import Criterion, Live, iso  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from evals.release import probes as pr  # noqa: E402
from evals.release import scale_in_drill as drill  # noqa: E402

PROJECT = "csci599-a4-tests"
CHANNEL = "9081726354"
HOST = "csci599-a4-gate-x7y8z9-uc.a.run.app"
T0 = datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC)
IDLE = drill.DEFAULT_IDLE_MINUTES * 60.0
CASE = uuid.UUID("0b6f3c1e-5d0a-4c1e-9a51-7f2d3c4b5a61")
FACT = uuid.UUID("2d8b5e30-7f2c-4e30-9c73-91f5e6d7c8b3")
PROBES = (("parked_case", CASE), ("memory_fact", FACT))
REVISION = {service: f"{service}-00007-abc" for service in names.SERVICES}
CHECK_NAME = monitoring.load_uptime_check()["display_name"]


def at(seconds: float) -> str:
    return iso(T0 + timedelta(seconds=seconds))


def row(service: str, instance: str, seconds: float, revision: str | None = None) -> dict[str, Any]:
    return {"time": at(seconds), "service": service, "revision": revision or REVISION[service], "instance": instance}


def drill_rows() -> list[dict[str, Any]]:
    """An old instance of each service a minute before the idle window; new instances during the read-back after it:
    desk's page at 1230 s (and desk's call to counterparty a second later), gate's page at 1240 s."""
    rows = [row(service, f"old-{names.IMAGE_OF_SERVICE[service]}", -60) for service in names.SERVICES]
    rows += [row(names.DESK, "new-desk", IDLE + 30), row(names.COUNTERPARTY, "new-counterparty", IDLE + 31)]
    rows.append(row(names.GATE, "new-gate", IDLE + 40))
    return rows


def read_back() -> dict[str, Any]:
    return {
        "reads": [
            {"kind": "parked_case", "probe": str(CASE), "service": names.DESK, "time": at(IDLE + 30), "shown": True},
            {"kind": "memory_fact", "probe": str(FACT), "service": names.GATE, "time": at(IDLE + 40), "shown": True},
        ]
    }


def completion(resends: int = 0) -> dict[str, Any]:
    return {"cases": [{"kind": "parked_case", "probe": str(CASE), "completed": True}], "resends": resends}


def report(digest: str = "a" * 64) -> dict[str, Any]:
    probes = [{"kind": kind, "id": str(key), "found": True, "tables": [], "sha256": digest} for kind, key in PROBES]
    return {"record": db_report.RECORD, "ok": True, "mode": "probes", "probes": probes}


def probe_read(execution: str, digest: str = "a" * 64) -> dict[str, Any]:
    return {"schema": "a4-db-read/1", "read_utc": at(0), "execution": execution, "report": report(digest)}


def journal(**changes: Any) -> dict[str, Any]:
    restore = [{"action": "resume", "job": job, "passed": True} for job in names.SCHEDULER_JOBS]
    restore.append({"action": drill.RECREATE_ACTION, "job": None, "passed": True})
    base: dict[str, Any] = {
        "schema": drill.JOURNAL_SCHEMA,
        "idle": {"started_utc": at(0), "ended_utc": at(IDLE)},
        "revisions": {"before": dict(REVISION), "after": dict(REVISION)},
        "pause": [{"action": drill.DELETE_ACTION, "passed": True}],
        "restore": restore,
    }
    return base | changes


def by_id(criteria: Sequence[Criterion]) -> dict[str, Criterion]:
    return {criterion.id: criterion for criterion in criteria}


def verdicts(record: dict[str, Any]) -> dict[str, bool | None]:
    return {criterion["id"]: criterion["passed"] for criterion in record["criteria"]}


def request_entries(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows as Cloud Logging prints request log entries, with the host and a query string in the URL."""
    return [
        {
            "timestamp": item["time"],
            "resource": {"labels": {"service_name": item["service"], "revision_name": item["revision"]}},
            "labels": {"instanceId": item["instance"]},
            "httpRequest": {"requestMethod": "GET", "status": 200, "requestUrl": f"https://{HOST}/cases?x=1"},
        }
        for item in rows
    ]


class FakeCloud:
    """A recording test double for gcloud: the latest ready revisions, probe reads by execution of the migration job,
    the request log, the two scheduler jobs, and uptime checks and alert policies kept in memory."""

    def __init__(
        self,
        *,
        fail: tuple[str, object] | None = None,
        revisions: dict[str, str] | None = None,
        paused: set[str] | None = None,
    ) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.fail = fail  # ("execute", n) fails the n-th execution; (verb, job) fails a scheduler command
        self.revisions = revisions or dict(REVISION)
        self.executions = 0
        self.paused: set[str] = set(paused or ())
        policy = monitoring.load_alert_policy()
        self.checks: list[dict[str, Any]] = [
            {"name": f"projects/{PROJECT}/uptimeCheckConfigs/{CHECK_NAME}-old", "displayName": CHECK_NAME}
        ]
        self.policies: list[dict[str, Any]] = [
            {
                "name": f"projects/{PROJECT}/alertPolicies/7000",
                "displayName": policy["displayName"],
                "notificationChannels": [f"projects/{PROJECT}/notificationChannels/{CHANNEL}"],
            }
        ]

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        a = tuple(argv)
        self.calls.append(a)
        if a[:3] == ("gcloud", "projects", "describe"):
            return Outcome(0, "424242424242\n", "")
        if "--format=value(status.latestReadyRevisionName)" in a:
            return Outcome(0, self.revisions[a[4]] + "\n", "")
        if "--format=value(status.url)" in a:
            return Outcome(0, f"https://{HOST}\n", "")
        if a[:4] == ("gcloud", "run", "jobs", "execute"):
            self.executions += 1
            if self.fail == ("execute", self.executions):
                return Outcome(1, "", "ERROR: the execution failed")
            return Outcome(0, f"{names.MIGRATE}-{self.executions}\n", "")
        if a[:3] == ("gcloud", "logging", "read"):
            if "cloud_run_job" in a[3]:
                return Outcome(0, json.dumps([{"jsonPayload": report()}]), "")
            return Outcome(0, json.dumps(request_entries(drill_rows())), "")
        if a[:3] == ("gcloud", "scheduler", "jobs"):
            if a[3] == "describe":
                return Outcome(0, ("PAUSED" if a[4] in self.paused else "ENABLED") + "\n", "")
            if self.fail == (a[3], a[4]) or (a[3] == "pause" and a[4] in self.paused):
                return Outcome(1, "", "ERROR: denied")
            if a[3] == "pause":
                self.paused.add(a[4])
            else:
                self.paused.discard(a[4])
            return Outcome(0, "", "")
        if a[:2] == ("gcloud", "monitoring"):
            return self.monitoring(a)
        return Outcome(2, "", "unexpected command")

    def monitoring(self, a: tuple[str, ...]) -> Outcome:
        kind, verb = a[2], a[3]
        pool = self.checks if kind == "uptime" else self.policies
        if verb in ("list", "list-configs"):
            return Outcome(0, json.dumps(pool), "")
        if verb == "delete":
            pool[:] = [item for item in pool if monitoring.last_segment(item["name"]) != a[4]]
            return Outcome(0, "", "")
        if (kind, verb) == ("uptime", "create"):
            name = f"projects/{PROJECT}/uptimeCheckConfigs/{a[4]}-new"
            self.checks.append({"name": name, "displayName": a[4]})
            return Outcome(0, name + "\n", "")
        if (kind, verb) == ("policies", "create"):
            policy = json.loads(next(part for part in a if part.startswith("--policy=")).split("=", 1)[1])
            channel = next(part for part in a if part.startswith("--notification-channels=")).split("=", 1)[1]
            policy["name"] = f"projects/{PROJECT}/alertPolicies/7001"
            policy["notificationChannels"] = [f"projects/{PROJECT}/notificationChannels/{channel}"]
            self.policies.append(policy)
            return Outcome(0, policy["name"] + "\n", "")
        return Outcome(2, "", "unexpected command")


class FakeTime:
    """A test double for the clock and the sleep: a sleep moves the clock, after the hook has seen it."""

    def __init__(self, hook: Callable[[float], None] | None = None) -> None:
        self.now = T0
        self.sleeps: list[float] = []
        self.hook = hook

    def clock(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if self.hook is not None:
            self.hook(seconds)
        self.now += timedelta(seconds=seconds)


def steps(calls: Sequence[tuple[str, ...]]) -> list[str]:
    """The kinds of the commands in order, repeats of a kind folded and the job log reads left out."""
    labels: list[str] = []
    for call in calls:
        joined = " ".join(call)
        if call[:3] == ("gcloud", "projects", "describe"):
            label = "number"
        elif "latestReadyRevisionName" in joined:
            label = "revision"
        elif "status.url" in joined:
            label = "url"
        elif call[:4] == ("gcloud", "run", "jobs", "execute"):
            label = "execute"
        elif call[:3] == ("gcloud", "logging", "read"):
            label = "job-log" if "cloud_run_job" in joined else "requests"
        elif call[:3] == ("gcloud", "scheduler", "jobs"):
            label = call[3]
        else:
            label = call[1]
        if label != "job-log" and (not labels or labels[-1] != label):
            labels.append(label)
    return labels


def live_arguments(out: Path, *extra: str) -> list[str]:
    probes = [part for kind, key in PROBES for part in ("--probe", f"{kind}:{key}")]
    return ["--project", PROJECT, *probes, "--channel", CHANNEL, "--live", "--out", str(out), *extra]


def run_main(arguments: Sequence[str], cloud: FakeCloud, fake: FakeTime) -> tuple[int, str]:
    """The exit status and everything printed (standard output and standard error)."""
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
        status = drill.main(list(arguments), live=Live(PROJECT, cloud), sleep=fake.sleep, clock=fake.clock)
    return status, printed.getvalue()


def writes_read_back(path: Path) -> Callable[[float], None]:
    """A sleep hook standing in for the probe writer: it writes the read-back file during the hold."""

    def hook(seconds: float) -> None:
        if seconds == pr.HOLD_POLL_SECONDS and not path.exists():
            path.write_text(json.dumps(read_back()), encoding="ascii")

    return hook


class CommandTests(unittest.TestCase):
    def test_a_scheduler_job_is_paused_or_resumed_by_name_location_and_project(self) -> None:
        argv = pr.scheduler_job(PROJECT, "pause", names.TICK_DESK)
        self.assertEqual(argv[:5], ("gcloud", "scheduler", "jobs", "pause", names.TICK_DESK))
        self.assertEqual(argv[5:], (f"--location={names.REGION}", f"--project={PROJECT}"))
        self.assertEqual(pr.scheduler_job(PROJECT, "resume", names.TICK_GATE)[3], "resume")
        for verb, job in (("delete", names.TICK_DESK), ("pause", "another-job")):
            with self.subTest(verb=verb, job=job), self.assertRaises(ValueError):
                pr.scheduler_job(PROJECT, verb, job)

    def test_a_dry_run_prints_the_plan_with_placeholders_and_runs_nothing(self) -> None:
        cloud = FakeCloud()
        out = io.StringIO()
        arguments = ["--project", PROJECT, "--probe", f"parked_case:{CASE}", "--channel", CHANNEL]
        with contextlib.redirect_stdout(out):
            status = drill.main(arguments, live=Live(PROJECT, cloud))
        text = out.getvalue()
        self.assertEqual(status, 0)
        self.assertEqual(cloud.calls, [])
        for job in names.SCHEDULER_JOBS:
            self.assertIn(f"gcloud scheduler jobs pause {job}", text)
            self.assertIn(f"gcloud scheduler jobs resume {job}", text)
        self.assertIn("gcloud monitoring uptime delete '<check-id>'", text)
        self.assertIn("--notification-channels=<channel>", text)
        self.assertIn(f"--project={drill.PROJECT_PLACEHOLDER}", text)
        self.assertNotIn(PROJECT, text)
        self.assertNotIn(CHANNEL, text)

    def test_bad_arguments_are_refused_without_echoing_the_channel(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "drill.json"
            existing = Path(folder) / "old-read-back.json"
            existing.write_text("{}", encoding="ascii")
            refused = {
                "at least 15 minutes": [*live_arguments(out), "--idle-minutes", "10"],
                "needs --channel": [a for a in live_arguments(out) if a not in ("--channel", CHANNEL)],
                "new --out file": live_arguments(out)[:-2],
                "numeric id": ["x1" if a == CHANNEL else a for a in live_arguments(out)],
                "new paths": [*live_arguments(out), "--read-back", str(existing)],
            }
            for reason, arguments in refused.items():
                with self.subTest(reason):
                    cloud, printed = FakeCloud(), io.StringIO()
                    with contextlib.redirect_stderr(printed), self.assertRaises(SystemExit) as raised:
                        drill.main(arguments, live=Live(PROJECT, cloud))
                    self.assertEqual(raised.exception.code, 2)
                    self.assertEqual(cloud.calls, [])
                    self.assertIn(reason, printed.getvalue())
                    self.assertNotIn(CHANNEL, printed.getvalue())
            self.assertFalse(out.exists())


class JudgeTests(unittest.TestCase):
    def judge(
        self,
        *,
        rows: list[dict[str, Any]] | None = None,
        record: dict[str, Any] | None = None,
        after_hash: str = "a" * 64,
        back: dict[str, Any] | None = None,
        done: dict[str, Any] | None = None,
        files: bool = True,
    ) -> dict[str, Criterion]:
        return by_id(
            drill.judge(
                probe_read("e1"),
                probe_read("e2", after_hash),
                journal() if record is None else record,
                rows=drill_rows() if rows is None else rows,
                read_back=(back or read_back()) if files else None,
                completion=(done or completion()) if files else None,
            )
        )

    def test_a_clean_drill_with_the_probe_writers_files_passes_every_criterion(self) -> None:
        found = self.judge()
        for criterion in found.values():
            self.assertTrue(criterion.passed, (criterion.id, criterion.measured, criterion.note))
        services = found["new_instances"].measured["services"]
        self.assertEqual(services[names.COUNTERPARTY]["new_instances"], ["new-counterparty"])
        self.assertEqual(services[names.DESK]["instances_before"], ["old-desk"])

    def test_without_the_probe_writers_files_the_result_is_incomplete(self) -> None:
        found = {key: criterion.passed for key, criterion in self.judge(files=False).items()}
        self.assertEqual(
            found,
            {
                "new_instances": True,
                "probes_equal": True,
                "read_back_on_new_instances": None,
                "complete_no_resends": None,
                "restored": True,
            },
        )

    def test_a_service_without_a_request_after_the_idle_window_fails_with_a_note(self) -> None:
        rows = [item for item in drill_rows() if item["instance"] != "new-counterparty"]
        found = self.judge(rows=rows)["new_instances"]
        self.assertFalse(found.passed)
        self.assertEqual(found.measured["services"][names.COUNTERPARTY]["note"], "no request after the idle window")

    def test_an_old_instance_or_another_revision_after_the_idle_window_fails(self) -> None:
        on_old = [item | {"instance": "old-desk"} if item["instance"] == "new-desk" else item for item in drill_rows()]
        other_revision = [*drill_rows(), row(names.GATE, "new-gate", IDLE + 50, f"{names.GATE}-00008-new")]
        moved = journal(revisions={"before": dict(REVISION), "after": REVISION | {names.DESK: "desk-00008-new"}})
        for label, rows, record in (
            ("an old instance", on_old, None),
            ("another revision in the rows", other_revision, None),
            ("another latest ready revision", None, moved),
        ):
            with self.subTest(label):
                self.assertFalse(self.judge(rows=rows, record=record)["new_instances"].passed)

    def test_rows_of_a_revision_replaced_before_the_drill_are_superseded_not_a_failure(self) -> None:
        """The probe writer's parked-case switch leaves desk rows on two earlier revisions minutes before the drill.

        Targets: evals.release.scale_in_drill:new_instances_criterion
        """
        earlier = [
            row(names.DESK, "fault-desk", -400, f"{names.DESK}-00005-flt"),
            row(names.DESK, "clean-desk", -300, f"{names.DESK}-00006-cln"),
        ]
        found = self.judge(rows=[*earlier, *drill_rows()])["new_instances"]
        self.assertTrue(found.passed, found.measured)
        desk = found.measured["services"][names.DESK]
        self.assertEqual(desk["superseded_revisions_before"], [f"{names.DESK}-00005-flt", f"{names.DESK}-00006-cln"])
        self.assertEqual(desk["instances_before"], ["clean-desk", "fault-desk", "old-desk"])
        only_earlier = [*earlier, *(item for item in drill_rows() if item["instance"] != "old-desk")]
        found = self.judge(rows=only_earlier)["new_instances"]
        self.assertIsNone(found.passed)
        self.assertIn("latest ready revision", found.measured["services"][names.DESK]["note"])

    def test_a_service_without_a_request_before_the_idle_window_is_unmeasured(self) -> None:
        rows = [item for item in drill_rows() if item["instance"] != "old-counterparty"]
        found = self.judge(rows=rows)["new_instances"]
        self.assertIsNone(found.passed)
        self.assertIn("no request before", found.measured["services"][names.COUNTERPARTY]["note"])

    def test_a_request_during_the_idle_window_is_counted_but_is_not_an_old_instance(self) -> None:
        rows = [*drill_rows(), row(names.DESK, "new-desk", IDLE / 2)]
        found = self.judge(rows=rows)["new_instances"]
        self.assertTrue(found.passed)
        self.assertEqual(found.measured["services"][names.DESK]["requests_during"], 1)

    def test_a_read_back_before_the_window_unshown_or_missing_fails(self) -> None:
        early = read_back()
        early["reads"][0] |= {"time": at(-60)}
        unshown = read_back()
        unshown["reads"][1] |= {"shown": False}
        missing = {"reads": read_back()["reads"][:1]}
        for label, back in (("before the window", early), ("not shown", unshown), ("a probe not read", missing)):
            with self.subTest(label):
                self.assertFalse(self.judge(back=back)["read_back_on_new_instances"].passed)
        gone = self.judge(back=missing)["read_back_on_new_instances"].measured["probes_not_read_back"]
        self.assertEqual(gone, [{"kind": "memory_fact", "probe": str(FACT)}])

    def test_a_changed_hash_or_a_resend_fails(self) -> None:
        self.assertFalse(self.judge(after_hash="b" * 64)["probes_equal"].passed)
        self.assertFalse(self.judge(done=completion(resends=1))["complete_no_resends"].passed)

    def test_restored_needs_both_jobs_resumed_and_the_monitoring_recreated(self) -> None:
        failed = journal()
        failed["restore"][1] = failed["restore"][1] | {"passed": False}
        unmade = journal()
        unmade["restore"] = unmade["restore"][:2]
        for label, record in (("a failed resume", failed), ("no recreation", unmade)):
            with self.subTest(label):
                self.assertFalse(self.judge(record=record)["restored"].passed)
        nothing = self.judge(record=journal(pause=[], restore=[]))["restored"]
        self.assertIsNone(nothing.passed)
        self.assertEqual(nothing.note, "the drill paused nothing")
        empty = self.judge(record={})
        for key in ("new_instances", "read_back_on_new_instances", "restored"):
            self.assertIsNone(empty[key].passed, key)


class LiveDrillTests(unittest.TestCase):
    def test_a_live_drill_pauses_waits_reads_back_and_restores_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out, back = Path(folder) / "drill.json", Path(folder) / "read-back.json"
            cloud, fake = FakeCloud(), FakeTime(writes_read_back(back))
            status, printed = run_main(live_arguments(out, "--read-back", str(back)), cloud, fake)
            text = out.read_text(encoding="ascii")
        record = json.loads(text)
        self.assertEqual(status, 1, printed)
        self.assertEqual(
            verdicts(record),
            {
                "new_instances": True,
                "probes_equal": True,
                "read_back_on_new_instances": True,
                "complete_no_resends": None,
                "restored": True,
            },
        )
        self.assertFalse(record["complete"])
        self.assertIn(f"{drill.CHECK}: incomplete", printed)
        self.assertEqual(fake.sleeps, [IDLE, pr.HOLD_POLL_SECONDS, pr.LOG_SETTLE_SECONDS])
        self.assertEqual(
            steps(cloud.calls),
            [
                "number",
                "monitoring",
                "pause",
                "revision",
                "execute",
                "revision",
                "requests",
                "resume",
                "url",
                "monitoring",
            ],
        )
        requests = next(call for call in cloud.calls if steps([call]) == ["requests"])
        self.assertIn(f'timestamp>="{iso(T0 - drill.LOOKBACK)}"', requests[3])
        self.assertEqual(cloud.paused, set())
        self.assertEqual([item["displayName"] for item in cloud.checks], [CHECK_NAME])
        self.assertEqual(len(cloud.policies), 1)
        self.assertEqual(record["journal"]["idle"], {"started_utc": at(0), "ended_utc": at(IDLE)})
        self.assertTrue(record["journal"]["hold"]["read_back_file_seen"])
        self.assertEqual(record["probe_writer_files"]["read_back"], "read at the end of the run")
        for value in (PROJECT, CHANNEL, "run.app", "x=1"):
            self.assertNotIn(value, text)
            self.assertNotIn(value, printed)

    def test_an_interrupt_during_the_idle_window_still_restores_and_writes_the_result(self) -> None:
        def interrupt(seconds: float) -> None:
            if seconds == IDLE:
                raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "drill.json"
            cloud = FakeCloud()
            status, _ = run_main(live_arguments(out), cloud, FakeTime(interrupt))
            record = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(status, 1)
        self.assertEqual(record["journal"]["stopped"], "stopped by KeyboardInterrupt")
        found = verdicts(record)
        self.assertIsNone(found["new_instances"])
        self.assertFalse(found["probes_equal"])
        self.assertTrue(found["restored"])
        self.assertEqual(cloud.paused, set())
        self.assertEqual(len(cloud.checks), 1)
        self.assertEqual(len(cloud.policies), 1)

    def test_a_failed_pause_skips_the_wait_and_restores_every_paused_action(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "drill.json"
            cloud, fake = FakeCloud(fail=("pause", names.TICK_GATE)), FakeTime()
            status, _ = run_main(live_arguments(out), cloud, fake)
            record = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(status, 1)
        self.assertEqual(fake.sleeps, [])
        self.assertIn("pause action failed", record["journal"]["stopped"])
        actions = [(step["action"], step.get("job")) for step in record["journal"]["restore"]]
        self.assertEqual(actions, [*(("resume", job) for job in names.SCHEDULER_JOBS), (drill.RECREATE_ACTION, None)])
        self.assertTrue(verdicts(record)["restored"])
        self.assertEqual(cloud.paused, set())

    def test_a_failed_first_read_skips_the_wait_and_restores(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "drill.json"
            cloud, fake = FakeCloud(fail=("execute", 1)), FakeTime()
            status, _ = run_main(live_arguments(out), cloud, fake)
            record = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(status, 1)
        self.assertEqual(fake.sleeps, [])
        self.assertIn("first probe read failed", record["journal"]["stopped"])
        self.assertLess(steps(cloud.calls).index("pause"), steps(cloud.calls).index("execute"))
        self.assertTrue(verdicts(record)["restored"])
        self.assertEqual(cloud.paused, set())


class ReadWindowTests(unittest.TestCase):
    """Checks: T-DEP-05"""

    def test_the_jobs_are_paused_before_the_first_read_and_resumed_after_the_last(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "drill.json"
            cloud = FakeCloud()
            run_main(live_arguments(out), cloud, FakeTime())
        kinds = [(steps([call]) or ["job-log"])[0] for call in cloud.calls]
        reads = [index for index, kind in enumerate(kinds) if kind == "execute"]
        pauses = [index for index, kind in enumerate(kinds) if kind == "pause"]
        resumes = [index for index, kind in enumerate(kinds) if kind == "resume"]
        self.assertEqual(len(pauses), 2)
        self.assertEqual(len(resumes), 2)
        self.assertLess(max(pauses), min(reads))
        self.assertGreater(min(resumes), max(reads))

    def test_jobs_the_probe_writer_left_paused_count_as_paused_and_are_resumed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "drill.json"
            cloud, fake = FakeCloud(paused=set(names.SCHEDULER_JOBS)), FakeTime()
            run_main(live_arguments(out), cloud, fake)
            record = json.loads(out.read_text(encoding="ascii"))
        pauses = [step for step in record["journal"]["pause"] if step["action"] == "pause"]
        self.assertEqual([step["state"] for step in pauses], ["PAUSED", "PAUSED"])
        self.assertTrue(all(step["passed"] for step in pauses))
        self.assertEqual(fake.sleeps[0], IDLE)
        self.assertTrue(verdicts(record)["restored"])
        self.assertEqual(cloud.paused, set())

    def test_a_failed_resume_is_printed_with_the_command(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "drill.json"
            cloud = FakeCloud(fail=("resume", names.TICK_DESK))
            _, printed = run_main(live_arguments(out), cloud, FakeTime())
            record = json.loads(out.read_text(encoding="ascii"))
        self.assertIn(
            f"resume it by hand: gcloud scheduler jobs resume {names.TICK_DESK}", printed.replace(PROJECT, "<p>")
        )
        self.assertFalse(verdicts(record)["restored"])

    def test_a_result_that_would_hold_the_channel_id_is_not_written(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "drill.json"
            cloud = FakeCloud(revisions={service: f"{service}-{CHANNEL}" for service in names.SERVICES})
            status, printed = run_main(live_arguments(out), cloud, FakeTime())
            self.assertFalse(out.exists())
        self.assertEqual(status, 1)
        self.assertIn("holds the channel id", printed)
        self.assertNotIn(CHANNEL, printed)
        self.assertEqual(cloud.paused, set())
        self.assertTrue(drill.holds(f"x-{CHANNEL}", CHANNEL))
        self.assertFalse(drill.holds(f"1{CHANNEL}", CHANNEL))


class JudgeMainTests(unittest.TestCase):
    def test_the_live_result_with_the_probe_writers_files_is_judged_complete(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            out, back = folder / "drill.json", folder / "read-back.json"
            run_main(live_arguments(out, "--read-back", str(back)), FakeCloud(), FakeTime(writes_read_back(back)))
            done = folder / "completion.json"
            done.write_text(json.dumps(completion()), encoding="ascii")
            final = folder / "final.json"
            arguments = ["judge", "--before", str(out), "--after", str(out), "--rows", str(out), "--drill", str(out)]
            arguments += ["--read-back", str(back), "--completion", str(done), "--out", str(final)]
            with contextlib.redirect_stdout(io.StringIO()):
                status = drill.main(arguments)
            record = json.loads(final.read_text(encoding="ascii"))
        self.assertEqual(status, 0)
        self.assertTrue(record["passed"])
        self.assertTrue(record["complete"])

    def test_separate_saved_reads_without_the_drill_file_stay_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            paths = {}
            for key, value in (
                ("before", probe_read("e1")),
                ("after", probe_read("e2")),
                ("rows", {"schema": "a4-request-rows/1", "rows": drill_rows()}),
                ("read-back", read_back()),
                ("completion", completion()),
            ):
                paths[key] = folder / f"{key}.json"
                paths[key].write_text(json.dumps(value), encoding="ascii")
            arguments = ["judge", *(part for key, path in paths.items() for part in (f"--{key}", str(path)))]
            final = folder / "final.json"
            with contextlib.redirect_stdout(io.StringIO()):
                status = drill.main([*arguments, "--out", str(final)])
            found = verdicts(json.loads(final.read_text(encoding="ascii")))
            broken = folder / "broken.json"
            broken.write_text("{", encoding="ascii")
            with contextlib.redirect_stderr(io.StringIO()):
                unreadable = drill.main([*arguments, "--drill", str(broken), "--out", str(folder / "other.json")])
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                drill.main([*arguments, "--out", str(final)])
        self.assertEqual(status, 1)
        self.assertEqual(
            found,
            {
                "new_instances": None,
                "probes_equal": True,
                "read_back_on_new_instances": None,
                "complete_no_resends": True,
                "restored": None,
            },
        )
        self.assertEqual(unreadable, 2)
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
