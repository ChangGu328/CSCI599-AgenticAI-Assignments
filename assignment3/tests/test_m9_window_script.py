"""Offline tests of ``scripts/m9_window.py`` (the M9 window-end tooling).

Nothing here calls gcloud, the network, the state bucket or the instance. The cloud is a
TEST DOUBLE: ``FakeGcloud`` answers the read-only gcloud commands of the tool from
synthetic log entries, object names, a manifest and ledger lines written here in the
shapes of the deployed instance (invented ids, a synthetic project id and number,
reserved example domains). These tests show what the tool computes from such evidence,
not that the deployed window is valid: that is what a run against the instance shows.
Secret-like values are assembled at run time, so that this file holds none.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / "src"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

SCRIPT = ROOT / "scripts" / "m9_window.py"
DOC = ROOT / "deploy" / "m9-window-end.md"


def _load() -> Any:
    name = "a3_m9_window_under_test"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered before execution: dataclasses look their module up by name.
    sys.modules[name] = module
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = saved
    return module


m9: Any = _load()

PROJECT = "demo-proj-a3x"
NUMBER = "987654321098"
BUCKET = "csci599-a3-state-" + NUMBER
LOGIN = "synthlogin"
START = datetime(2026, 11, 15, 9, 20, 57, tzinfo=UTC)
DIGEST = "sha256:" + "ab" * 32
BUILD = "0123abcd4567"
BOOT_A = "aaaaaaaaaaa1"
BOOT_B = "bbbbbbbbbbb2"
LOG_STREAM = "stdout"


def z(moment: datetime) -> str:
    """A Cloud Logging time stamp (microseconds, Z)."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def at(text: str) -> datetime:
    moment: datetime | None = m9.parse_time(text)
    assert moment is not None
    return moment


def fixed(moment: datetime) -> Callable[[], datetime]:
    def clock() -> datetime:
        return moment

    return clock


def start_record(root: Path) -> None:
    """The synthetic M7 record of the window start, in the shape the tool reads."""
    path = root / "planning" / "evidence" / "m7-freeze-and-window-start-20261115.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "window": {"start_utc": "2026-11-15T09:20:57Z"},
        "freeze": {"image_digest": DIGEST, "build_id_on_instance": BUILD},
    }
    path.write_text(json.dumps(record), encoding="ascii")


@contextlib.contextmanager
def temp_root() -> Iterator[Path]:
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        start_record(root)
        yield root


def quiet(function: Callable[[], Any]) -> tuple[Any, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        value = function()
    return value, out.getvalue(), err.getvalue()


# --- The test double of the cloud -----------------------------------------------------------


class FakeGcloud:
    """TEST DOUBLE of the read-only gcloud commands. Every call must pass the tool's own
    read-only check; anything else fails the test."""

    def __init__(
        self,
        entries: dict[str, list[dict[str, Any]]],
        objects: dict[str, bytes],
        conditions: Sequence[dict[str, Any]] = (),
    ) -> None:
        self.entries = entries
        self.objects = objects
        self.conditions = list(conditions)
        self.calls: list[list[str]] = []

    @staticmethod
    def group_of(query: str) -> str:
        if 'logName:"varlog%2Fsystem"' in query:
            return "platform"
        if "%2Frequests" in query:
            return "requests"
        if "protoPayload.serviceName" in query:
            return "audit"
        if "jsonPayload.event=" in query:
            return "sync"
        return "app"

    def __call__(self, argv: Sequence[str]) -> Any:
        words = list(argv)
        self.calls.append(words)
        if not m9.read_only(words):
            raise AssertionError(f"not a read-only command: {words[:4]}")
        prefix = f"gs://{BUCKET}/"
        if words[1:4] == ["config", "get-value", "project"]:
            return m9.Result(0, (PROJECT + "\n").encode(), b"")
        if words[1:3] == ["logging", "read"]:
            return self.logging(words)
        if words[1:3] == ["storage", "ls"]:
            path = words[3][len(prefix) :]
            names = self.ls(path)
            if not names:
                return m9.Result(1, b"", b"ERROR: One or more URLs matched no objects.")
            return m9.Result(0, "\n".join(prefix + name for name in names).encode(), b"")
        if words[1:3] == ["storage", "cat"]:
            return m9.Result(0, self.objects[words[3][len(prefix) :]], b"")
        if words[1:5] == ["beta", "run", "instances", "describe"]:
            body = {"status": {"conditions": self.conditions}}
            return m9.Result(0, json.dumps(body).encode(), b"")
        raise AssertionError(f"unexpected command {words[:4]}")

    def logging(self, words: list[str]) -> Any:
        query = words[3]
        limit = int(next(word for word in words if word.startswith("--limit=")).split("=")[1])
        low_match = re.search(r'timestamp>="([^"]+)"', query)
        assert low_match is not None
        low = at(low_match.group(1))
        upper = re.search(r'timestamp(<=?)"([^"]+)"', query)
        assert upper is not None
        high, inclusive = at(upper.group(2)), upper.group(1) == "<="
        assert 'resource.labels.instance_name="csci599-a3"' in query
        selected = [
            entry
            for entry in self.entries.get(self.group_of(query), [])
            if low <= at(entry["timestamp"])
            and (at(entry["timestamp"]) <= high if inclusive else at(entry["timestamp"]) < high)
        ]
        selected.sort(key=lambda entry: at(entry["timestamp"]))
        return m9.Result(0, json.dumps(selected[:limit]).encode(), b"")

    def ls(self, path: str) -> list[str]:
        if path.endswith("**"):
            return sorted(name for name in self.objects if name.startswith(path[:-2]))
        children: set[str] = set()
        for name in self.objects:
            if name.startswith(path):
                rest = name[len(path) :]
                children.add(path + (rest.split("/", 1)[0] + "/" if "/" in rest else rest))
        return sorted(children)


_insert = iter(range(1, 10**6))


def entry(moment: datetime, payload: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    """A Cloud Logging entry of the instance in the shape of ``gcloud logging read``."""
    record: dict[str, Any] = {
        "insertId": f"ins{next(_insert):08d}",
        "logName": f"projects/{PROJECT}/logs/run.googleapis.com%2F{LOG_STREAM}",
        "resource": {
            "type": "cloud_run_instance",
            "labels": {
                "instance_name": "csci599-a3",
                "location": "us-west2",
                "project_id": PROJECT,
            },
        },
        "labels": {"app": "csci599-a3", "instanceId": "f0" * 40},
        "severity": "INFO",
        "timestamp": z(moment),
    }
    if payload is not None:
        record["jsonPayload"] = payload
    record.update(extra)
    return record


def heartbeat(moment: datetime, boot: str, local: str = "ok") -> dict[str, Any]:
    beat = {
        "ts": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "bootId": boot,
        "buildId": BUILD,
        "imageDigest": DIGEST,
        "uptimeSeconds": 12.5,
        "status": "degraded",
        "chatAvailable": True,
        "dependencies": {"local_model": local, "telegram": "ok", "cloud_fallback": "not_built"},
        "processes": {"gateway": "running", "router": "running"},
        "restartSwitch": "enabled",
        "googleTokenCreated": None,
    }
    return entry(
        moment,
        {"kind": "heartbeat", "bootId": boot, "component": "a3-supervisor", "heartbeat": beat},
    )


def line(moment: datetime, kind: str, boot: str, **fields: Any) -> dict[str, Any]:
    return entry(moment, {"kind": kind, "bootId": boot, "component": "a3-supervisor", **fields})


def job_line(
    moment: datetime, job: str, outcome: str, execution: str, trigger: str = "schedule"
) -> dict[str, Any]:
    payload = {
        "kind": "job_run",
        "bootId": BOOT_B,
        "component": "a3-proactive",
        "job": job,
        "trigger": trigger,
        "outcome": outcome,
        "catchUp": False,
        "markerDecision": "deliver" if outcome == "delivered" else "",
        "items": 1 if outcome == "delivered" else 0,
        "executionId": execution,
        "takenSlot": "",
        "operatorPath": "",
        "source": "cron",
        "error": "",
        "latencyMs": 2000,
        "function": "hermes_plugins.a3_assistant.proactive.run_job",
    }
    return entry(moment, payload, severity="ERROR")


# --- Sanitizer -------------------------------------------------------------------------------


class SanitizerTests(unittest.TestCase):
    def sanitizer(self) -> Any:
        sanitizer = m9.Sanitizer(LOGIN)
        sanitizer.add_literal(NUMBER, "<number>")
        sanitizer.add_literal(PROJECT, "<project>")
        return sanitizer

    def test_identifiers_become_placeholders(self) -> None:
        sanitizer = self.sanitizer()
        credentials_url = "https://" + "demo" + ":" + "pw" + "@" + "a3-demo.example.com/x?q=1"
        text = (
            f"project {PROJECT} number {NUMBER} bucket {BUCKET} chat 12345678 "
            f"mail owner@example.com host a3-demo-xyz.us-west2.run.app tail laptop.tail9.ts.net "
            f"ip 10.1.2.3 url {credentials_url} by {LOGIN}"
        )
        out = sanitizer.text(text)
        for value in (
            PROJECT,
            NUMBER,
            "owner@example.com",
            "12345678",
            "10.1.2.3",
            "a3-demo",
            "run.app",
            "ts.net",
            LOGIN,
            "pw@",
        ):
            self.assertNotIn(value, out)
        for placeholder in (
            "<project>",
            "<number>",
            "csci599-a3-state-<number>",
            "<email>",
            "<host>",
            "<ip>",
            "<id>",
            "<operator>",
        ):
            self.assertIn(placeholder, out)
        self.assertIn("https://<host>/x?q=1", out)
        self.assertGreater(sanitizer.counts["numeric_id"], 0)
        self.assertGreater(sanitizer.counts["url_host"], 0)

    def test_dates_times_and_ordinary_numbers_stay(self) -> None:
        sanitizer = self.sanitizer()
        text = "at 2026-11-15T12:00:02.331244Z stamp 20261115T092101Z took 10787 s, 6.22s"
        self.assertEqual(sanitizer.text(text), text)

    def test_structural_ids_of_their_form_are_kept(self) -> None:
        sanitizer = self.sanitizer()
        numeric_hex = "0123456789012345"
        record = {
            "id": numeric_hex,
            "refs": [numeric_hex, "not an id 1234567"],
            "bootId": "123456789012",
            "executionId": "1" * 32,
            "name": "evidence/heartbeat/20261115/20261115T092101Z-c33ecb670cae.json",
            "note": f"see {numeric_hex}",
            "text": "evidence/heartbeat/20261115/",
        }
        out = sanitizer.value(record)
        self.assertEqual(out["id"], numeric_hex)
        self.assertEqual(out["refs"][0], numeric_hex)
        self.assertEqual(out["refs"][1], "not an id <id>")
        self.assertEqual(out["bootId"], "123456789012")
        self.assertEqual(out["executionId"], "1" * 32)
        self.assertEqual(out["name"], record["name"])
        self.assertEqual(out["note"], "see <id>")
        self.assertEqual(out["text"], "evidence/heartbeat/<id>/")

    def test_literals_are_replaced_in_structural_fields_too(self) -> None:
        sanitizer = self.sanitizer()
        out = sanitizer.value({"name": f"state/x/{PROJECT}/y"})
        self.assertEqual(out["name"], "state/x/<project>/y")

    def test_login_is_matched_as_a_word_only(self) -> None:
        sanitizer = self.sanitizer()
        self.assertEqual(sanitizer.text(f"{LOGIN}x and x{LOGIN}"), f"{LOGIN}x and x{LOGIN}")
        self.assertEqual(sanitizer.text(f"by {LOGIN.upper()}."), "by <operator>.")
        # A generic or short login is not masked: it would hide ordinary words.
        self.assertEqual(m9.Sanitizer("user").text("user"), "user")

    def test_output_check_refuses_non_ascii_secret_shapes_and_leftovers(self) -> None:
        sanitizer = self.sanitizer()
        forbidden = sanitizer.forbidden()
        self.assertEqual(m9.output_problems("x", "plain text\n", forbidden), [])
        self.assertTrue(m9.output_problems("x", "caf" + chr(233), forbidden))
        shaped = "tsk" + "ey-" + "a" * 24
        self.assertTrue(m9.output_problems("x", shaped, forbidden))
        self.assertTrue(m9.output_problems("x", f"left {PROJECT}", forbidden))
        self.assertTrue(m9.output_problems("x", f"left {LOGIN}", forbidden))
        problems = m9.output_problems("x", f"left {PROJECT}", forbidden)
        self.assertTrue(all(PROJECT not in problem for problem in problems))

    def test_json_lines_are_ascii(self) -> None:
        sanitizer = self.sanitizer()
        record = sanitizer.value({"text": "r" + chr(233) + "sum" + chr(0x4E2D)})
        line = m9.dumps_line(record)
        self.assertTrue(line.isascii())
        self.assertEqual(json.loads(line)["text"], "r" + chr(233) + "sum" + chr(0x4E2D))


# --- Read-only guard and the bucket variable -------------------------------------------------


class ReadOnlyTests(unittest.TestCase):
    def test_only_the_fixed_read_only_set_with_quiet_passes(self) -> None:
        allowed = [
            ["gcloud", "logging", "read", "x", "--format=json", "--quiet"],
            ["gcloud", "storage", "ls", "gs://b/x", "--quiet"],
            ["gcloud", "storage", "cat", "gs://b/x", "--quiet"],
            ["gcloud", "config", "get-value", "project", "--quiet"],
            [
                "gcloud",
                "beta",
                "run",
                "instances",
                "describe",
                "csci599-a3",
                "--format=json(status.conditions)",
                "--quiet",
            ],
        ]
        refused = [
            ["gcloud", "logging", "read", "x", "--format=json"],
            [
                "gcloud",
                "beta",
                "run",
                "instances",
                "describe",
                "csci599-a3",
                "--format=json",
                "--quiet",
            ],
            ["gcloud", "beta", "run", "instances", "update", "csci599-a3", "--quiet"],
            ["gcloud", "beta", "run", "instances", "stop", "csci599-a3", "--quiet"],
            ["gcloud", "secrets", "versions", "access", "latest", "--secret=x", "--quiet"],
            ["gcloud", "storage", "rm", "gs://b/x", "--quiet"],
            ["gcloud", "storage", "cp", "a", "gs://b/x", "--quiet"],
            ["gcloud", "logging", "write", "x", "y", "--quiet"],
            ["sh", "-c", "gcloud logging read x --quiet"],
        ]
        for argv in allowed:
            self.assertTrue(m9.read_only(argv), argv)
        for argv in refused:
            self.assertFalse(m9.read_only(argv), argv)
            with self.assertRaises(m9.Refused):
                m9.system_runner(argv)

    def test_cat_reads_only_manifests_and_the_ledger_blobs_they_name(self) -> None:
        fake = FakeGcloud({}, {"control/restart-cadence.json": b"{}"})
        cloud = m9.Cloud(fake, BUCKET)
        for name in (
            "control/restart-cadence.json",
            "state/blobs/" + "c" * 64,
            "state/snapshots/x/manifest.json",
        ):
            with self.assertRaises(m9.Refused):
                cloud.cat(name)
        self.assertEqual(fake.calls, [])

    def test_an_empty_or_unset_bucket_variable_is_refused_before_any_path(self) -> None:
        for env in (
            {},
            {"A3_STATE_BUCKET": ""},
            {"A3_STATE_BUCKET": "   "},
            {"A3_STATE_BUCKET": "other-bucket"},
            {"A3_STATE_BUCKET": "csci599-a3-state-"},
        ):
            with self.subTest(env=env), temp_root() as root:
                fake = FakeGcloud({}, {})
                with self.assertRaises(m9.Refused):
                    m9.export_command(
                        root,
                        "2026-11-15T09:20:57Z",
                        "2026-11-15T11:20:57Z",
                        None,
                        "planning/evidence",
                        env,
                        fake,
                    )
                self.assertEqual(fake.calls, [])
                self.assertFalse((root / ".artifacts").exists())
                self.assertEqual(
                    sorted(p.name for p in (root / "planning" / "evidence").iterdir()),
                    ["m7-freeze-and-window-start-20261115.json"],
                )

    def test_main_returns_3_and_starts_nothing_without_the_bucket(self) -> None:
        calls: list[Sequence[str]] = []

        def recorder(argv: Sequence[str]) -> Any:
            calls.append(argv)
            raise AssertionError("no command may run")

        env = {key: value for key, value in os.environ.items() if key != "A3_STATE_BUCKET"}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(m9, "system_runner", recorder),
        ):
            code, _, err = quiet(
                lambda: m9.main(
                    ["export", "--since", "2026-11-15T09:20:57Z", "--until", "2026-11-15T11:20:57Z"]
                )
            )
        self.assertEqual(code, 3)
        self.assertIn("A3_STATE_BUCKET", err)
        self.assertEqual(calls, [])

    def test_bounds_are_checked(self) -> None:
        env = {"A3_STATE_BUCKET": BUCKET}
        with temp_root() as root:
            fake = FakeGcloud({}, {})
            clock = fixed(START + timedelta(hours=3))
            for since, until in (
                ("2026-11-15 09:20:57", "2026-11-15T11:20:57Z"),
                ("2026-11-15T11:20:57Z", "2026-11-15T09:20:57Z"),
                ("2026-11-15T09:20:57Z", "2026-11-16T11:20:57Z"),
            ):
                with self.assertRaises(m9.UsageError):
                    m9.export_command(
                        root, since, until, None, "planning/evidence", env, fake, clock
                    )
            with self.assertRaises(m9.UsageError):
                m9.export_command(
                    root,
                    "2026-11-15T09:20:57Z",
                    "2026-11-15T11:20:57Z",
                    "planning/out",
                    "planning/evidence",
                    env,
                    fake,
                    clock,
                )
            self.assertEqual(fake.calls, [])


# --- end ------------------------------------------------------------------------------------


class EndTests(unittest.TestCase):
    def reading(self, moment: datetime) -> Any:
        return m9.Reading(moment, m9.DATE_SOURCE, moment + timedelta(milliseconds=300))

    def test_refused_and_nothing_written_before_48_hours(self) -> None:
        with temp_root() as root:
            early = START + timedelta(hours=48) - timedelta(seconds=1)
            code, _, err = quiet(lambda: m9.end_command(root, self.reading(early)))
            self.assertEqual(code, 3)
            self.assertIn("nothing was written", err)
            self.assertEqual(m9.end_records(root), [])

    def test_written_once_at_48_hours_and_never_recreated(self) -> None:
        with temp_root() as root:
            end = START + timedelta(hours=48)
            code, out, _ = quiet(lambda: m9.end_command(root, self.reading(end)))
            self.assertEqual(code, 0)
            records = m9.end_records(root)
            self.assertEqual(
                [path.name for path in records], ["m9-window-end-20261117T092057Z.json"]
            )
            content = records[0].read_bytes()
            self.assertTrue(content.isascii())
            data = json.loads(content)
            self.assertEqual(data["window"]["start_utc"], "2026-11-15T09:20:57Z")
            self.assertEqual(data["window"]["end_utc"], "2026-11-17T09:20:57Z")
            self.assertEqual(data["window"]["end_source"], "date -u '+%Y-%m-%dT%H:%M:%SZ'")
            self.assertEqual(data["window"]["elapsed_seconds"], 172800)
            self.assertIn("minimum", data["minimum"])
            self.assertIn("2026-11-17T09:20:57Z", out)
            later = end + timedelta(minutes=5)
            code, _, err = quiet(lambda: m9.end_command(root, self.reading(later)))
            self.assertEqual(code, 3)
            self.assertIn("never recreated", err)
            self.assertEqual(records[0].read_bytes(), content)
            self.assertEqual(len(m9.end_records(root)), 1)

    def test_dry_run_writes_nothing(self) -> None:
        with temp_root() as root:
            code, out, _ = quiet(
                lambda: m9.end_command(
                    root, self.reading(START + timedelta(hours=49)), dry_run=True
                )
            )
            self.assertEqual(code, 0)
            self.assertIn("dry run", out)
            self.assertEqual(m9.end_records(root), [])

    def test_missing_start_record_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as name, self.assertRaises((m9.Refused, OSError)):
            m9.end_command(Path(name), self.reading(START + timedelta(hours=49)))


# --- Heartbeat gaps -------------------------------------------------------------------------


def beats(start: datetime, count: int, boot: str, step: int = 60) -> list[Any]:
    return [m9.Beat(start + timedelta(seconds=step * index), boot) for index in range(count)]


class GapTests(unittest.TestCase):
    def gaps(
        self, points: list[Any], planned: list[Any], since: datetime, until: datetime
    ) -> list[Any]:
        result: list[Any] = m9.heartbeat_gaps(points, since, until, planned, 177.0, 180.0)
        return result

    def test_planned_slot_and_normal_gaps(self) -> None:
        base = datetime(2026, 11, 15, 12, 30, 0, tzinfo=UTC)
        before = beats(base, 7, BOOT_A)  # 12:30:00 .. 12:36:00
        after = beats(base + timedelta(seconds=360 + 139), 3, BOOT_B)  # gap of 139 s
        planned = [m9.Beat(base + timedelta(seconds=401), BOOT_A)]
        gaps = self.gaps(before + after, planned, base, after[-1].ts)
        largest = max(gaps, key=lambda gap: gap.seconds)
        self.assertTrue(largest.planned)
        self.assertEqual(largest.limit, 177.0)
        self.assertAlmostEqual(largest.seconds, 139.0)
        self.assertFalse(any(gap.over for gap in gaps))

    def test_limits_are_applied_by_kind(self) -> None:
        base = datetime(2026, 11, 15, 12, 0, 0, tzinfo=UTC)
        for seconds, planned_line, over in (
            (179, False, False),
            (181, False, True),
            (176, True, False),
            (178, True, True),
        ):
            with self.subTest(seconds=seconds, planned=planned_line):
                first = m9.Beat(base, BOOT_A)
                second = m9.Beat(
                    base + timedelta(seconds=seconds), BOOT_B if planned_line else BOOT_A
                )
                planned = [m9.Beat(base + timedelta(seconds=5), BOOT_A)] if planned_line else []
                gap = self.gaps([first, second], planned, base, second.ts)[1]
                self.assertEqual(gap.over, over)
                self.assertEqual(gap.planned, planned_line)

    def test_boot_change_after_a_planned_restart_line_is_a_planned_slot(self) -> None:
        """The heartbeat of the same watch tick can follow the planned_restart line, so the
        line lies before the gap; the boot change after a boot that logged it decides."""
        base = datetime(2026, 11, 15, 6, 37, 9, tzinfo=UTC)
        last_old = m9.Beat(base + timedelta(milliseconds=500), BOOT_A)
        first_new = m9.Beat(base + timedelta(seconds=111), BOOT_B)
        planned = [m9.Beat(base, BOOT_A)]
        gap = self.gaps([last_old, first_new], planned, last_old.ts, first_new.ts)[1]
        self.assertTrue(gap.planned)

    def test_platform_replacement_is_a_normal_gap(self) -> None:
        base = datetime(2026, 11, 15, 17, 12, 27, tzinfo=UTC)
        old, new = m9.Beat(base, BOOT_A), m9.Beat(base + timedelta(seconds=94), BOOT_B)
        earlier_planned = [m9.Beat(base - timedelta(hours=2), "ccccccccccc3")]
        gap = self.gaps([old, new], earlier_planned, base, new.ts)[1]
        self.assertFalse(gap.planned)
        self.assertEqual(gap.limit, 180.0)
        self.assertFalse(gap.over)

    def test_window_edges_are_gaps_too(self) -> None:
        since = START
        until = START + timedelta(minutes=10)
        points = [m9.Beat(START + timedelta(seconds=200), BOOT_A)]
        gaps = self.gaps(points, [], since, until)
        self.assertEqual([gap.edge for gap in gaps], ["window_start", "window_end"])
        self.assertTrue(gaps[0].over)
        self.assertTrue(gaps[1].over)
        report = m9.gap_report(gaps, 1)
        self.assertEqual(len(report["over_limit"]), 2)
        self.assertEqual(report["largest"][0]["seconds"], 400.0)


# --- Jobs: the watcher grid, daily slots and the delivery pairing ---------------------------


def defs() -> Any:
    return m9.job_definitions()


def run(
    job: str,
    finished: datetime,
    outcome: str = "silent",
    execution: str = "",
    trigger: str = "schedule",
    latency: float = 2.0,
) -> Any:
    return m9.Run(
        job, trigger, outcome, finished, finished - timedelta(seconds=latency), execution, False, ""
    )


def watcher_runs(start: datetime, end: datetime, offset: Callable[[int], float]) -> list[Any]:
    runs: list[Any] = []
    slot = m9.ceil_to(start, 300)
    index = 0
    while slot < end:
        runs.append(run("a3-watcher", slot + timedelta(seconds=offset(index))))
        slot += timedelta(seconds=300)
        index += 1
    return runs


class WatcherTests(unittest.TestCase):
    since = datetime(2026, 11, 15, 12, 0, 30, tzinfo=UTC)
    until = datetime(2026, 11, 15, 14, 0, 30, tzinfo=UTC)

    def test_definitions_come_from_the_registration_module(self) -> None:
        loaded = defs()
        self.assertEqual(loaded.zone_name, "America/Los_Angeles")
        self.assertEqual(loaded.briefing.strftime("%H:%M"), "08:00")
        self.assertEqual(loaded.recap.strftime("%H:%M"), "18:00")
        self.assertEqual(loaded.watcher_step, 300)
        self.assertEqual(loaded.grace, timedelta(minutes=120))

    def test_jitter_of_a_few_seconds_is_no_missed_slot(self) -> None:
        offsets = [10.0, 10.3, 13.1, 10.2, 12.9, 10.0]
        runs = watcher_runs(self.since, self.until, lambda index: offsets[index % len(offsets)])
        report = m9.watcher_report(defs(), runs, [], self.since, self.until)
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual(report["matched_slots"], report["expected_slots"])
        self.assertGreater(report["raw_intervals"]["over_step"], 0)
        self.assertLessEqual(report["raw_intervals"]["max_seconds"], 303.0)

    def restart(self, down: datetime, up: datetime) -> Any:
        return m9.RestartGap(
            down - timedelta(seconds=30), up + timedelta(seconds=1), BOOT_A, BOOT_B, True, down, up
        )

    def test_slot_inside_a_restart_gap_passes_with_a_catch_up_run(self) -> None:
        down = datetime(2026, 11, 15, 12, 38, 0, tzinfo=UTC)
        up = datetime(2026, 11, 15, 12, 45, 50, tzinfo=UTC)  # the 12:40 slot is missed
        runs = [
            r
            for r in watcher_runs(self.since, self.until, lambda index: 12.0)
            if not down <= r.finished <= up
        ]
        runs.append(run("a3-watcher", up + timedelta(seconds=30)))  # catch-up in the 12:45 slot
        report = m9.watcher_report(defs(), runs, [self.restart(down, up)], self.since, self.until)
        self.assertEqual(report["verdict"], "pass", report["missed_slots"])
        self.assertEqual(
            [item["slot_utc"] for item in report["expected_missed_with_catch_up"]],
            ["2026-11-15T12:40:00Z"],
        )
        self.assertEqual(report["expected_missed_with_catch_up"][0]["catch_up_after_seconds"], 28.0)

    def test_slot_inside_a_restart_gap_without_catch_up_fails(self) -> None:
        down = datetime(2026, 11, 15, 12, 38, 0, tzinfo=UTC)
        up = datetime(2026, 11, 15, 12, 44, 0, tzinfo=UTC)
        runs = [
            r
            for r in watcher_runs(self.since, self.until, lambda index: 12.0)
            if not down <= r.finished <= up + timedelta(minutes=10)
        ]
        runs.append(run("a3-watcher", up + timedelta(seconds=420)))  # 7 minutes after the boot
        report = m9.watcher_report(defs(), runs, [self.restart(down, up)], self.since, self.until)
        self.assertEqual(report["verdict"], "fail")
        self.assertIn(
            {"slot_utc": "2026-11-15T12:40:00Z", "in_restart_gap": True}, report["missed_slots"]
        )

    def test_missed_slot_outside_a_restart_and_duplicates_fail(self) -> None:
        runs = watcher_runs(self.since, self.until, lambda index: 12.0)
        missing = [r for r in runs if r.finished != datetime(2026, 11, 15, 13, 0, 12, tzinfo=UTC)]
        report = m9.watcher_report(defs(), missing, [], self.since, self.until)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(
            report["missed_slots"], [{"slot_utc": "2026-11-15T13:00:00Z", "in_restart_gap": False}]
        )
        doubled = [*runs, run("a3-watcher", datetime(2026, 11, 15, 13, 1, 40, tzinfo=UTC))]
        report = m9.watcher_report(defs(), doubled, [], self.since, self.until)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(
            report["duplicate_slots"], [{"slot_utc": "2026-11-15T13:00:00Z", "runs": 2}]
        )

    def test_last_slot_without_its_run_yet_is_open_not_missed(self) -> None:
        until = datetime(2026, 11, 15, 14, 0, 5, tzinfo=UTC)
        runs = [
            r for r in watcher_runs(self.since, until, lambda index: 12.0) if r.finished < until
        ]
        report = m9.watcher_report(defs(), runs, [], self.since, until)
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual(report["open_slots_at_export_end"], ["2026-11-15T14:00:00Z"])


def ledger_lines(*records: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(record, v=1) for record in records]


class DeliveryTests(unittest.TestCase):
    since = START
    until = START + timedelta(hours=24)
    slot = datetime(2026, 11, 15, 16, 0, tzinfo=UTC)  # 08:00 in Los Angeles
    execution = "e" * 32

    def ledger(self, records: list[dict[str, Any]], snapshot: datetime | None = None) -> Any:
        return m9.Ledger.of(records, snapshot or self.until)

    def briefing(
        self,
        record_id: str = "1" * 16,
        execution: str | None = None,
        ts: str = "2026-11-15T16:00:14Z",
    ) -> dict[str, Any]:
        return {
            "kind": "briefing",
            "id": record_id,
            "ts": ts,
            "job": "a3-briefing",
            "trigger": "schedule",
            "execution_id": execution or self.execution,
            "retry_of": "",
            "supersedes": "",
        }

    def delivery(
        self, refs: list[str], outcome: str = "delivered", record_id: str = "d" * 16
    ) -> dict[str, Any]:
        return {
            "kind": "delivery",
            "id": record_id,
            "ts": "2026-11-15T16:05:15Z",
            "refs": refs,
            "execution_id": self.execution,
            "outcome": outcome,
        }

    def report(
        self, runs: list[Any], records: list[dict[str, Any]], snapshot: datetime | None = None
    ) -> Any:
        loaded = defs()
        return m9.daily_report(
            "a3-briefing",
            loaded.briefing,
            loaded,
            runs,
            self.ledger(records, snapshot),
            [],
            self.since,
            self.until,
        )

    def test_one_delivered_run_paired_with_one_delivery_record(self) -> None:
        runs = [run("a3-briefing", self.slot + timedelta(seconds=14), "delivered", self.execution)]
        report = self.report(runs, ledger_lines(self.briefing(), self.delivery(["1" * 16])))
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual((report["expected"], report["delivered"]), (1, 1))
        self.assertEqual(report["slots"][0]["delivery"][0]["status"], "paired")
        self.assertEqual(report["slots"][0]["slot_local"], "2026-11-15T08:00 PST")

    def test_two_delivery_records_for_one_run_are_a_duplicate(self) -> None:
        runs = [run("a3-briefing", self.slot + timedelta(seconds=14), "delivered", self.execution)]
        records = ledger_lines(
            self.briefing(),
            self.delivery(["1" * 16]),
            self.delivery(["1" * 16], record_id="c" * 16),
        )
        report = self.report(runs, records)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["slots"][0]["delivery"][0]["status"], "duplicate_delivery_records")
        duplicates = m9.duplicate_report(self.ledger(records), defs().zone, self.since, self.until)
        self.assertEqual(duplicates["verdict"], "fail")

    def test_missing_delivery_record_fails_unless_recent(self) -> None:
        runs = [run("a3-briefing", self.slot + timedelta(seconds=14), "delivered", self.execution)]
        report = self.report(runs, ledger_lines(self.briefing()))
        self.assertEqual(report["slots"][0]["delivery"][0]["status"], "missing_delivery_record")
        self.assertEqual(report["verdict"], "fail")
        recent = self.report(
            runs, ledger_lines(self.briefing()), snapshot=self.slot + timedelta(minutes=10)
        )
        self.assertEqual(recent["slots"][0]["delivery"][0]["status"], "pending")
        self.assertEqual(recent["verdict"], "pass")
        pairing = m9.pairing_report(
            runs,
            self.ledger(ledger_lines(self.briefing()), self.slot + timedelta(minutes=10)),
            self.since,
            self.until,
        )
        self.assertEqual(pairing["verdict"], "open")

    def test_two_delivered_runs_in_one_slot_and_a_missed_slot(self) -> None:
        runs = [
            run("a3-briefing", self.slot + timedelta(seconds=14), "delivered", self.execution),
            run("a3-briefing", self.slot + timedelta(minutes=3), "delivered", "f" * 32),
        ]
        self.assertEqual(self.report(runs, [])["slots"][0]["status"], "duplicate")
        missed = self.report([], [])
        self.assertEqual((missed["verdict"], missed["missed"]), ("fail", 1))
        loaded = defs()
        open_report = m9.daily_report(
            "a3-briefing",
            loaded.briefing,
            loaded,
            [],
            self.ledger([]),
            [],
            self.since,
            self.slot + timedelta(minutes=30),
        )
        self.assertEqual((open_report["verdict"], open_report["open"]), ("open", 1))

    def test_run_now_that_took_the_slot_counts_once(self) -> None:
        taken = m9.Run(
            "a3-briefing",
            "run_now",
            "delivered",
            self.slot + timedelta(minutes=20),
            self.slot + timedelta(minutes=19),
            self.execution,
            False,
            "2026-11-15T08:00",
        )
        report = self.report([taken], ledger_lines(self.briefing(), self.delivery(["1" * 16])))
        self.assertEqual(report["slots"][0]["status"], "delivered")

    def test_a_queued_record_is_not_final_and_no_duplicate(self) -> None:
        """The ledger lets a later final outcome replace a queued one, so a queued record and
        the final record after it pair the run once; a queued record alone is pending."""
        queued = dict(self.delivery(["1" * 16], "queued", "a" * 16), ts="2026-11-15T16:01:00Z")
        run_now = run("a3-briefing", self.slot + timedelta(seconds=14), "delivered", self.execution)
        records = ledger_lines(self.briefing(), queued, self.delivery(["1" * 16]))
        item = m9.pair_run(run_now, self.ledger(records))
        self.assertEqual((item["status"], item["queued_records"]), ("paired", 1))
        duplicates = m9.duplicate_report(self.ledger(records), defs().zone, self.since, self.until)
        self.assertEqual(duplicates["verdict"], "pass")
        alone = m9.pair_run(run_now, self.ledger(ledger_lines(self.briefing(), queued)))
        self.assertEqual(alone["status"], "pending")

    def test_failed_delivery_with_a_delivered_resend(self) -> None:
        """A resend after a failed delivery is a later run (its own execution id) whose
        record names the first one in retry_of."""
        retry_execution = "f" * 32
        resend = dict(
            self.briefing("2" * 16, retry_execution, "2026-11-15T16:10:00Z"), retry_of="1" * 16
        )
        resend_delivery = dict(
            self.delivery(["2" * 16], record_id="b" * 16), execution_id=retry_execution
        )
        failed = self.delivery(["1" * 16], "failed")
        run_now = run("a3-briefing", self.slot + timedelta(seconds=14), "delivered", self.execution)
        item = m9.pair_run(
            run_now, self.ledger(ledger_lines(self.briefing(), failed, resend, resend_delivery))
        )
        self.assertEqual(
            (item["status"], item["delivery_outcome"]), ("delivered_on_retry", "failed")
        )
        item = m9.pair_run(run_now, self.ledger(ledger_lines(self.briefing(), failed)))
        self.assertEqual(item["status"], "not_delivered")

    def test_the_same_event_delivered_twice_is_a_duplicate(self) -> None:
        alert = {
            "kind": "alert",
            "ts": "2026-11-15T18:00:10Z",
            "job": "a3-watcher",
            "trigger": "schedule",
            "alert_kind": "meeting",
            "event_key_sha12": "a1b2c3d4e5f6",
            "retry_of": "",
            "supersedes": "",
        }
        records = ledger_lines(
            dict(alert, id="3" * 16, execution_id="1" * 32),
            dict(alert, id="4" * 16, execution_id="2" * 32, ts="2026-11-15T18:05:10Z"),
            {
                "kind": "delivery",
                "id": "5" * 16,
                "ts": "2026-11-15T18:06:00Z",
                "refs": ["3" * 16],
                "execution_id": "1" * 32,
                "outcome": "delivered",
            },
            {
                "kind": "delivery",
                "id": "6" * 16,
                "ts": "2026-11-15T18:11:00Z",
                "refs": ["4" * 16],
                "execution_id": "2" * 32,
                "outcome": "delivered",
            },
        )
        report = m9.duplicate_report(self.ledger(records), defs().zone, self.since, self.until)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["duplicate_handed_over_groups"][0]["records"], 2)


# --- Paging and the whole export and reconciliation ----------------------------------------


def window_fixture(since: datetime, until: datetime) -> FakeGcloud:
    """A two-hour synthetic window: heartbeats every 60 s on two boots with a planned
    restart at 09:37, watcher runs every 5 minutes (one delivered alert), routing, a
    state change, platform, request and audit lines, snapshot lines, and the bucket."""
    app: list[dict[str, Any]] = []
    objects: dict[str, bytes] = {}
    restart = datetime(2026, 11, 15, 9, 37, 5, tzinfo=UTC)
    boot_complete = datetime(2026, 11, 15, 9, 38, 1, tzinfo=UTC)
    moment = datetime(2026, 11, 15, 9, 21, 1, tzinfo=UTC)
    while moment <= until:
        if moment < restart - timedelta(seconds=10) or moment >= boot_complete:
            boot = BOOT_A if moment < restart else BOOT_B
            app.append(heartbeat(moment, boot))
            name = f"evidence/heartbeat/{moment:%Y%m%d}/{moment:%Y%m%dT%H%M%S}Z-{boot}.json"
            objects[name] = b"{}"
        moment += timedelta(seconds=60)
    app += [
        line(
            restart,
            "planned_restart",
            BOOT_A,
            slotUtc="2026-11-15T09:37:00Z",
            uptimeSeconds=1000,
            switch={"state": "enabled"},
        ),
        line(
            restart + timedelta(milliseconds=5),
            "shutdown_begin",
            BOOT_A,
            reason="planned_restart",
            signal=None,
        ),
        line(
            restart + timedelta(seconds=7),
            "shutdown_complete",
            BOOT_A,
            reason="planned_restart",
            seconds=6.7,
            exitStatus=0,
        ),
        line(
            restart + timedelta(seconds=4), "child_stopped", BOOT_A, child="gateway", exitStatus=1
        ),
        line(
            restart + timedelta(seconds=20),
            "startup",
            BOOT_B,
            buildId=BUILD,
            imageDigest=DIGEST,
            configProblems=[],
        ),
        entry(
            restart + timedelta(seconds=23),
            {
                "kind": "restore",
                "bootId": BOOT_B,
                "component": "a3-state",
                "event": "restore",
                "outcome": "restored",
                "files_restored": 17,
                "snapshot_id": "20261115T093711Z-4dd5f8",
                "skipped_snapshots": [],
                "skipped_files": [],
            },
        ),
        line(restart + timedelta(seconds=25), "gateway_start_aligned", BOOT_B, waitSeconds=26.0),
        line(boot_complete - timedelta(milliseconds=1), "boot_complete", BOOT_B, seconds=36.0),
        line(
            boot_complete,
            "jobs_registered",
            BOOT_B,
            count=3,
            jobs=[
                {"name": "a3-briefing", "schedule": "0 8 * * *", "timezone": "America/Los_Angeles"},
                {"name": "a3-recap", "schedule": "0 18 * * *", "timezone": "America/Los_Angeles"},
                {
                    "name": "a3-watcher",
                    "schedule": "*/5 * * * *",
                    "timezone": "America/Los_Angeles",
                },
            ],
        ),
        entry(
            boot_complete + timedelta(seconds=8),
            {
                "kind": "state_change",
                "bootId": BOOT_B,
                "component": "a3-router",
                "event": "local_availability",
                "available": True,
                "cause": "probe",
            },
        ),
        entry(
            datetime(2026, 11, 15, 10, 12, 0, tzinfo=UTC),
            {
                "kind": "route_decision",
                "bootId": BOOT_B,
                "component": "a3-router",
                "requestId": "9" * 32,
                "source": "telegram",
                "target": "local",
                "reason": "simple_task",
                "localAvailable": True,
            },
        ),
        entry(
            datetime(2026, 11, 15, 10, 12, 3, tzinfo=UTC),
            {
                "kind": "route_result",
                "bootId": BOOT_B,
                "component": "a3-router",
                "requestId": "9" * 32,
                "servedModel": "gemma4-a3:e2b-mlx",
                "reason": "simple_task",
                "succeeded": True,
            },
        ),
        entry(
            datetime(2026, 11, 15, 10, 12, 4, tzinfo=UTC),
            {
                "kind": "web_request",
                "bootId": BOOT_B,
                "component": "a3-supervisor",
                "method": "POST",
                "path": "/v1/chat/completions",
                "status": 200,
            },
        ),
    ]
    alert_execution = "a" * 32
    slot = m9.ceil_to(since, 300)
    while slot <= until:
        finished = slot + timedelta(seconds=22)
        if finished <= until and not restart <= finished <= boot_complete:
            delivered = slot == datetime(2026, 11, 15, 10, 0, tzinfo=UTC)
            app.append(
                job_line(
                    finished,
                    "a3-watcher",
                    "delivered" if delivered else "silent",
                    alert_execution if delivered else f"{int(slot.timestamp()):032x}",
                )
            )
        slot += timedelta(seconds=300)
    sync = [
        entry(
            since + timedelta(minutes=minute, seconds=3),
            {
                "kind": "snapshot",
                "bootId": BOOT_A,
                "component": "a3-state",
                "event": "snapshot",
                "outcome": "complete",
                "ok": True,
                "snapshot_id": "20261115T093000Z-abcdef",
                "files": 17,
            },
        )
        for minute in range(0, 120, 15)
    ]
    platform = [
        entry(
            restart + timedelta(seconds=8),
            None,
            textPayload="Container called exit(0).",
            logName=f"projects/{PROJECT}/logs/run.googleapis.com%2Fvarlog%2Fsystem",
        ),
        entry(
            restart + timedelta(seconds=40),
            None,
            textPayload="Default STARTUP HTTP probe succeeded after 2 attempts for container "
            + chr(233)
            + ' on port 8080 path "/health".',
            logName=f"projects/{PROJECT}/logs/run.googleapis.com%2Fvarlog%2Fsystem",
        ),
    ]
    requests = [
        entry(
            restart + timedelta(seconds=15),
            None,
            httpRequest={
                "requestMethod": "GET",
                "requestUrl": "https://a3-demo-xyz.us-west2.run.app/health?probe=1",
                "status": 503,
                "userAgent": "GoogleStackdriverMonitoring-UptimeChecks(https://cloud.example.com/monitoring)",
                "remoteIp": "10.9.8.7",
                "latency": "0.002s",
            },
        ),
        entry(
            datetime(2026, 11, 15, 10, 30, 0, tzinfo=UTC),
            None,
            httpRequest={
                "requestMethod": "POST",
                "requestUrl": "https://a3-demo-xyz.us-west2.run.app/v1/chat/completions",
                "status": 401,
                "userAgent": "curl/8.7.1",
                "remoteIp": "10.9.8.7",
                "latency": "0.001s",
            },
        ),
    ]
    audit = [
        entry(
            boot_complete + timedelta(seconds=18),
            None,
            protoPayload={
                "methodName": "/Instances.ReplaceInstance",
                "serviceName": "run.googleapis.com",
                "resourceName": f"namespaces/{PROJECT}/instances/csci599-a3",
            },
            logName=f"projects/{PROJECT}/logs/cloudaudit.googleapis.com%2Fsystem_event",
        ),
    ]
    activity = ledger_lines(
        {
            "kind": "turn",
            "id": "7" * 16,
            "ts": "2026-11-15T10:12:05Z",
            "channel": "telegram",
            "session": "5a" * 8,
            "label": "deadlines",
            "tools": ["deadline_add", "deadline_list"],
            "route": "cloud",
            "outcome": "ok",
        },
        {
            "kind": "turn",
            "id": "8" * 16,
            "ts": "2026-11-15T10:40:05Z",
            "channel": "web_ui",
            "session": "5a" * 8,
            "label": "calendar",
            "tools": ["calendar_list_events"],
            "route": "cloud",
            "outcome": "ok",
        },
        {
            "kind": "turn",
            "id": "6" * 16,
            "ts": "2026-11-15T08:40:05Z",
            "channel": "web_ui",
            "session": "5a" * 8,
            "label": "weather",
            "tools": ["weather_forecast"],
            "route": "cloud",
            "outcome": "ok",
        },
    )
    deliveries = ledger_lines(
        {
            "kind": "alert",
            "id": "3" * 16,
            "ts": "2026-11-15T10:00:22Z",
            "job": "a3-watcher",
            "trigger": "schedule",
            "execution_id": alert_execution,
            "channel": "telegram",
            "trigger_time": "2026-11-15T10:00:00Z",
            "text": "Meeting soon with owner@example.com",
            "title": "Synthetic review",
            "event_key": "evt-synthetic-1",
            "marker": "deliver",
            "catch_up": False,
            "retry_of": "",
            "supersedes": "",
            "alert_kind": "meeting",
            "shown": True,
        },
        {
            "kind": "delivery",
            "id": "4" * 16,
            "ts": "2026-11-15T10:05:20Z",
            "refs": ["3" * 16],
            "execution_id": alert_execution,
            "outcome": "delivered",
            "delivery_time": "2026-11-15T10:00:25Z",
            "error": "",
        },
    )
    activity_body = "".join(json.dumps(record) + "\n" for record in activity).encode()
    deliveries_body = "".join(json.dumps(record) + "\n" for record in deliveries).encode()
    secret_body = b"never read"
    blobs = {
        hashlib.sha256(body).hexdigest(): body
        for body in (activity_body, deliveries_body, secret_body)
    }
    digest = {
        body: hashlib.sha256(body).hexdigest()
        for body in (activity_body, deliveries_body, secret_body)
    }
    manifest = {
        "schema": 1,
        "snapshot_id": "20261115T112000Z-abc123",
        "created_utc": "2026-11-15T11:20:00Z",
        "files": [
            {"path": "auth.json", "sha256": digest[secret_body]},
            {
                "path": "plugin-data/a3_assistant/ledger/activity-2026-11-15.jsonl",
                "sha256": digest[activity_body],
            },
            {
                "path": "plugin-data/a3_assistant/ledger/deliveries-2026-11-15.jsonl",
                "sha256": digest[deliveries_body],
            },
        ],
    }
    objects["state/snapshots/20261115T111500Z-abc123/manifest.json"] = b"{}"
    objects["state/snapshots/20261115T112000Z-abc123/manifest.json"] = json.dumps(manifest).encode()
    for key, body in blobs.items():
        objects[f"state/blobs/{key}"] = body
    objects["state/markers/a3-watcher/ev-0123abcd.claim"] = b""
    objects["state/markers/a3-watcher/ev-0123abcd.done"] = b""
    conditions = [
        {
            "type": "Running",
            "status": "True",
            "lastTransitionTime": "2026-11-15T09:38:08.553245Z",
            "message": "Started instance in 6.22s.",
        }
    ]
    return FakeGcloud(
        {"app": app, "sync": sync, "platform": platform, "requests": requests, "audit": audit},
        objects,
        conditions,
    )


class ExportTests(unittest.TestCase):
    since = START
    until = START + timedelta(hours=2)

    def test_paging_by_time_reads_every_entry_once(self) -> None:
        fake = window_fixture(self.since, self.until)
        cloud = m9.Cloud(fake, BUCKET)
        group = dict(m9.LOG_GROUPS)["app"]
        entries = m9.read_log_group(
            cloud, group, self.since, self.until, limit=25, slice_length=timedelta(minutes=40)
        )
        expected = sorted(fake.entries["app"], key=lambda item: at(item["timestamp"]))
        self.assertEqual(
            [item["insertId"] for item in entries],
            [
                item["insertId"]
                for item in expected
                if self.since <= at(item["timestamp"]) <= self.until
            ],
        )
        self.assertGreater(cloud.calls["logging read"], 3)

    def export(
        self, root: Path, fake: FakeGcloud, evidence: str = "planning/evidence"
    ) -> tuple[int, str]:
        clock = fixed(self.until + timedelta(minutes=10))
        code, out, err = quiet(
            lambda: m9.export_command(
                root,
                m9.utc_text(self.since),
                m9.utc_text(self.until),
                None,
                evidence,
                {"A3_STATE_BUCKET": BUCKET},
                fake,
                clock,
                limit=40,
                slice_length=timedelta(minutes=45),
                operator=LOGIN,
            )
        )
        self.assertEqual(err, "")
        return code, out

    def test_export_writes_sanitized_ascii_files_and_a_summary(self) -> None:
        with temp_root() as root:
            fake = window_fixture(self.since, self.until)
            code, out = self.export(root, fake)
            self.assertEqual(code, 0)
            export_dir = root / ".artifacts" / "m9" / "export-20261115T113057Z"
            summary_path = root / "planning" / "evidence" / "m9-window-export-20261115T113057Z.json"
            self.assertTrue(summary_path.is_file())
            self.assertEqual(summary_path.read_bytes(), (export_dir / "export.json").read_bytes())
            summary = json.loads(summary_path.read_text(encoding="ascii"))
            self.assertTrue(summary["complete"])
            self.assertEqual(summary["kinds_present"]["present"], 6)
            for item in summary["files"]:
                content = (export_dir / f"{item['name']}.jsonl").read_bytes()
                self.assertEqual(hashlib.sha256(content).hexdigest(), item["sha256"])
                self.assertEqual(len(content.splitlines()), item["records"])
            everything = (
                b"".join(path.read_bytes() for path in sorted(export_dir.iterdir()))
                + summary_path.read_bytes()
            )
            self.assertTrue(everything.isascii())
            text = everything.decode("ascii")
            for value in (
                PROJECT,
                NUMBER,
                "owner@example.com",
                "Meeting soon",
                "Synthetic review",
                "evt-synthetic-1",
                "10.9.8.7",
                "a3-demo-xyz",
                "probe=1",
                LOGIN,
                "5a" * 8,
            ):
                self.assertNotIn(value, text)
            counts = {item["name"]: item["records"] for item in summary["files"]}
            self.assertEqual(counts["logs-heartbeat"], counts["bucket-heartbeat"])
            self.assertEqual(counts["logs-requests"], 2)
            self.assertEqual(counts["logs-audit"], 1)
            self.assertEqual(counts["ledger-activity"], 2)  # the 08:40Z turn is before the window
            self.assertEqual(counts["bucket-markers"], 2)
            requests = [
                json.loads(row)
                for row in (export_dir / "logs-requests.jsonl")
                .read_text(encoding="ascii")
                .splitlines()
            ]
            self.assertEqual(requests[0]["path"], "/health")
            self.assertEqual(
                requests[0]["userAgentFamily"], "GoogleStackdriverMonitoring-UptimeChecks"
            )
            self.assertNotIn("remoteIp", requests[0])
            deliveries = [
                json.loads(row)
                for row in (export_dir / "ledger-deliveries.jsonl")
                .read_text(encoding="ascii")
                .splitlines()
            ]
            self.assertNotIn("text", deliveries[0])
            self.assertEqual(
                deliveries[0]["event_key_sha12"],
                hashlib.sha256(b"evt-synthetic-1").hexdigest()[:12],
            )
            # Only the manifest and the two ledger blobs it names were read; never auth.json.
            cats = [call[3] for call in fake.calls if call[1:3] == ["storage", "cat"]]
            self.assertEqual(len(cats), 3)
            self.assertNotIn(hashlib.sha256(b"never read").hexdigest(), " ".join(cats))
            self.assertIn("summary: planning/evidence/m9-window-export-20261115T113057Z.json", out)
            self.assertTrue(all("--quiet" in call for call in fake.calls))

    def test_existing_export_directory_is_refused(self) -> None:
        with temp_root() as root:
            (root / ".artifacts" / "m9" / "export-20261115T113057Z").mkdir(parents=True)
            with self.assertRaises(m9.Refused):
                self.export(root, window_fixture(self.since, self.until))

    def test_reconciliation_reads_the_clock_once(self) -> None:
        """The recorded time and the file name come from one reading, even when the clock
        moves on between calls."""
        with temp_root() as root:
            self.assertEqual(self.export(root, window_fixture(self.since, self.until))[0], 0)
            ticks = iter(range(100))

            def ticking() -> datetime:
                return self.until + timedelta(minutes=20, seconds=next(ticks))

            _, out, _ = quiet(
                lambda: m9.reconcile_command(
                    root,
                    ".artifacts/m9/export-20261115T113057Z",
                    177.0,
                    180.0,
                    ".artifacts/m9/x",
                    ticking,
                )
            )
            written = sorted(
                (root / ".artifacts" / "m9" / "x").glob("m9-window-reconciliation-*.json")
            )
            self.assertEqual(
                [path.name for path in written], ["m9-window-reconciliation-20261115T114057Z.json"]
            )
            report = json.loads(written[0].read_text(encoding="ascii"))
            self.assertEqual(report["reconciled_utc"], "2026-11-15T11:40:57Z")
            self.assertIn(".artifacts/m9/x/m9-window-reconciliation-20261115T114057Z.json", out)

    def test_reconcile_of_the_export(self) -> None:
        with temp_root() as root:
            fake = window_fixture(self.since, self.until)
            self.assertEqual(self.export(root, fake, ".artifacts/m9/evidence")[0], 0)
            clock = fixed(self.until + timedelta(minutes=20))
            code, out, err = quiet(
                lambda: m9.reconcile_command(
                    root,
                    ".artifacts/m9/export-20261115T113057Z",
                    177.0,
                    180.0,
                    ".artifacts/m9/evidence",
                    clock,
                )
            )
            self.assertEqual(err, "")
            self.assertEqual(code, 4)  # the window is two hours long: the length rule fails
            path = (
                root
                / ".artifacts"
                / "m9"
                / "evidence"
                / "m9-window-reconciliation-20261115T114057Z.json"
            )
            self.assertTrue(path.read_bytes().isascii())
            report = json.loads(path.read_text(encoding="ascii"))
            verdicts = report["verdicts"]
            self.assertEqual(verdicts["window_length"], "fail")
            self.assertEqual(verdicts["heartbeat_gaps"], "pass")
            self.assertEqual(verdicts["production_unchanged"], "pass")
            self.assertEqual(verdicts["jobs"], "pass")
            self.assertEqual(verdicts["local_reachability"], "pass")
            self.assertEqual(verdicts["incidents"], "pass")
            self.assertEqual(verdicts["export"], "not_shown")  # no end record yet
            self.assertEqual(verdicts["skills"], "open")
            self.assertEqual(report["window_void_conditions_seen"], ["window_length"])
            rules = report["rules"]
            largest = rules["heartbeat_gaps"]["log_lines"]["largest"][0]
            self.assertEqual(
                (largest["kind"], largest["seconds"]), ("planned_restart_slot", 60.0 + 60.0)
            )
            self.assertEqual(rules["jobs"]["watcher"]["missed_slots"], [])
            self.assertEqual(rules["jobs"]["delivery_pairing"]["by_status"], {"paired": 1})
            self.assertTrue(rules["jobs"]["definitions"]["deployed_matches_definitions"])
            self.assertEqual(rules["incidents"]["probe_non_2xx_inside_restart_gaps"], 1)
            self.assertEqual(
                rules["incidents"]["other_non_2xx_requests"], {"/v1/chat/completions 401": 1}
            )
            self.assertEqual(
                rules["skills"]["skills"]["deadline_radar"]["tool_uses_lower_bound"], 2
            )
            self.assertEqual(report["restarts"][0]["kind"], "planned_restart")
            self.assertEqual(report["restarts"][0]["restore_files"], 17)
            self.assertEqual(report["boots_in_order"], [BOOT_A, BOOT_B])
            self.assertIn("window_length: fail", out)
            # The checked digests guard the files: a changed file is refused.
            target = root / ".artifacts" / "m9" / "export-20261115T113057Z" / "logs-heartbeat.jsonl"
            target.write_bytes(target.read_bytes() + b"{}\n")
            with self.assertRaises(m9.Refused):
                m9.reconcile_command(
                    root,
                    ".artifacts/m9/export-20261115T113057Z",
                    177.0,
                    180.0,
                    ".artifacts/m9/evidence",
                    clock,
                )


def record(moment: datetime, kind: str, boot: str = "", **fields: Any) -> dict[str, Any]:
    """A record of an export file, in the shape the export writes."""
    return {"ts": z(moment), "kind": kind, "bootId": boot, **fields}


def hm(hour: int, minute: int, second: float = 0.0) -> datetime:
    whole = int(second)
    micro = round((second - whole) * 1_000_000)
    return datetime(2026, 11, 15, hour, minute, whole, micro, tzinfo=UTC)


class IncidentTests(unittest.TestCase):
    """Maintenance pauses, a platform replacement, probes and an operator action, shaped
    like the incidents of the M7 window checks."""

    since = hm(16, 0)
    until = hm(18, 0)

    def data(self, audit: list[dict[str, Any]]) -> tuple[Any, Any, list[Any], list[dict[str, Any]]]:
        heartbeats = [m9.Beat(hm(16, 0, 27) + timedelta(seconds=60 * i), BOOT_A) for i in range(73)]
        heartbeats = [beat for beat in heartbeats if beat.ts <= hm(17, 12, 27)]
        heartbeats += [
            m9.Beat(hm(17, 14, 1) + timedelta(seconds=60 * i), BOOT_B) for i in range(45)
        ]
        lifecycle = m9.Lifecycle(
            [
                record(
                    hm(17, 13, 26.8),
                    "shutdown_begin",
                    BOOT_A,
                    reason="stop_signal",
                    signal="SIGTERM",
                ),
                record(hm(17, 13, 30), "child_stopped", BOOT_A, child="gateway", exitStatus=1),
                record(
                    hm(17, 13, 33.4),
                    "shutdown_complete",
                    BOOT_A,
                    reason="stop_signal",
                    seconds=6.6,
                    exitStatus=0,
                ),
                record(hm(17, 13, 46), "startup", BOOT_B),
                record(hm(17, 13, 48), "restore", BOOT_B, outcome="restored", files_restored=17),
                record(hm(17, 14, 1), "boot_complete", BOOT_B, seconds=15.0),
                record(hm(17, 30, 0), "child_stopped", BOOT_B, child="tailscaled", exitStatus=-9),
            ]
        )
        gaps = m9.restart_gaps(heartbeats, lifecycle, [])
        restarts = m9.restart_list(lifecycle, gaps, self.since, self.until)
        records: dict[str, list[dict[str, Any]]] = {name: [] for name in m9.FILES}
        records[m9.F_PLATFORM] = [
            record(
                hm(16, 27, 37.2),
                "platform",
                text="Cloud Run task pausing due to scheduled maintenance",
            ),
            record(
                hm(16, 28, 1.9),
                "platform",
                text="Cloud Run task resuming after scheduled maintenance",
            ),
            record(
                hm(17, 10, 16.2),
                "platform",
                text="Cloud Run task pausing due to scheduled maintenance",
            ),
            record(
                hm(17, 10, 40.9),
                "platform",
                text="Cloud Run task resuming after scheduled maintenance",
            ),
        ]
        records[m9.F_REQUESTS] = [
            record(
                hm(16, 27, 42),
                "request",
                path="/health",
                status=499,
                userAgentFamily="GoogleStackdriverMonitoring-UptimeChecks",
            ),
            record(
                hm(17, 10, 42),
                "request",
                path="/health",
                status=500,
                userAgentFamily="GoogleStackdriverMonitoring-UptimeChecks",
            ),
            record(hm(17, 13, 40), "request", path="/health", status=503, userAgentFamily=""),
            record(
                hm(17, 40, 0),
                "request",
                path="/v1/chat/completions",
                status=401,
                userAgentFamily="curl",
            ),
        ]
        records[m9.F_AUDIT] = audit
        data = m9.ExportData(".artifacts/x", {}, "0" * 64, self.since, self.until, None, records)
        return data, lifecycle, gaps, restarts

    def test_incidents_are_listed_with_utc_times(self) -> None:
        audit = [
            record(
                hm(17, 13, 55),
                "audit",
                methodName="/Instances.ReplaceInstance",
                log="system_event",
                principalPresent=False,
            )
        ]
        data, lifecycle, gaps, restarts = self.data(audit)
        self.assertEqual([item["kind"] for item in restarts], ["platform_replacement"])
        self.assertEqual(restarts[0]["heartbeat_gap_seconds"], 94.0)
        self.assertEqual(restarts[0]["restore_files"], 17)
        report = m9.incident_report(data, lifecycle, restarts, gaps, [], [])
        self.assertEqual(report["verdict"], "pass")
        kinds = [item["kind"] for item in report["items"]]
        self.assertEqual(
            kinds,
            [
                "maintenance_pause",
                "probe_non_2xx_outside_restart_gaps",
                "maintenance_pause",
                "probe_non_2xx_outside_restart_gaps",
                "platform_replacement",
                "child_exit_outside_shutdown",
            ],
        )
        self.assertEqual(report["items"][0]["seconds"], 24.7)
        self.assertTrue(report["items"][3]["during_maintenance_pause"])  # 2 s after the resume
        self.assertEqual(report["probe_non_2xx_inside_restart_gaps"], 1)
        self.assertEqual(report["other_non_2xx_requests"], {"/v1/chat/completions 401": 1})
        self.assertEqual([item["id"] for item in report["items"]], [1, 2, 3, 4, 5, 6])
        self.assertTrue(all(item["timezone"] == "UTC" for item in report["items"]))

    def test_an_operator_action_and_a_gap_over_its_limit_are_void(self) -> None:
        audit = [
            record(
                hm(17, 50, 0),
                "audit",
                methodName="/Instances.UpdateInstance",
                log="activity",
                principalPresent=True,
            )
        ]
        data, lifecycle, gaps, restarts = self.data(audit)
        over = [
            {
                "from_utc": z(hm(17, 0)),
                "to_utc": z(hm(17, 3, 1)),
                "seconds": 181.0,
                "limit": 180.0,
                "source": "log_lines",
            }
        ]
        report = m9.incident_report(data, lifecycle, restarts, gaps, over, [])
        self.assertEqual(report["verdict"], "fail")
        void = [item["kind"] for item in report["items"] if item["void"]]
        self.assertEqual(void, ["heartbeat_gap_over_limit", "operator_action"])
        production = m9.production_report([], audit, lifecycle, {})
        self.assertEqual(len(production["audit"]["operator_actions_with_principal"]), 1)


class LocalReachabilityTests(unittest.TestCase):
    since = hm(10, 0)
    until = hm(11, 0)

    def beats(self, statuses: list[str]) -> list[dict[str, Any]]:
        return [
            record(
                self.since + timedelta(seconds=30 + 60 * index),
                "heartbeat",
                BOOT_A,
                dependencies={"local_model": status},
            )
            for index, status in enumerate(statuses)
        ]

    def test_an_outage_with_its_lines_is_a_listed_period(self) -> None:
        statuses = ["ok"] * 20 + ["down"] * 5 + ["ok"] * 35
        lines = [
            record(
                self.since + timedelta(seconds=30 + 60 * 20),
                "dependency_state",
                BOOT_A,
                dependency="local_model",
                status="down",
            ),
            record(
                self.since + timedelta(seconds=30 + 60 * 25),
                "dependency_state",
                BOOT_A,
                dependency="local_model",
                status="ok",
            ),
        ]
        report = m9.local_report(self.beats(statuses), lines, [], self.since, self.until)
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual(len(report["unavailable_periods"]), 1)
        self.assertEqual(report["unavailable_periods"][0]["heartbeats"], 5)
        self.assertEqual(report["failure_transitions_without_a_line"], [])
        unlogged = m9.local_report(self.beats(statuses), [], [], self.since, self.until)
        self.assertEqual(unlogged["verdict"], "fail")
        self.assertEqual(len(unlogged["failure_transitions_without_a_line"]), 2)

    def test_a_status_at_least_every_five_minutes(self) -> None:
        sparse = [beat for index, beat in enumerate(self.beats(["ok"] * 60)) if index % 6 == 0]
        report = m9.local_report(sparse, [], [], self.since, self.until)
        self.assertEqual(report["verdict"], "fail")
        self.assertGreater(report["widest_interval_seconds"], 300.0)
        self.assertEqual(
            m9.local_report([], [], [], self.since, self.until)["verdict"], "not_shown"
        )


class ProcedureTests(unittest.TestCase):
    def test_the_procedure_names_the_commands_and_the_rules(self) -> None:
        text = DOC.read_text(encoding="utf-8")
        self.assertTrue(text.isascii())
        for needle in (
            "scripts/m9_window.py end",
            "scripts/m9_window.py export",
            "scripts/m9_window.py reconcile",
            "A3_STATE_BUCKET",
            "--quiet",
            "60 minutes",
            "read-only",
        ):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
