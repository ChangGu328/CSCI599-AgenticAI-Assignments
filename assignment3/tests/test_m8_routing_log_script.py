"""Offline tests of ``scripts/m8_routing_log.py``: the routing log command of video step 10
and its offline checker (T-ROUTE-18).

Every log export here is a TEST DOUBLE: synthetic ``gcloud logging read --format=json``
entries built in this file with the fields the routing proxy writes
(``src/a3_router/logs.py``). The one gcloud call of ``run`` goes to a fake ``execute`` and
the clock is a fake that never sleeps. These tests show what the tool prints and what it
computes from such input. They do not show that gcloud accepts the projection, that Cloud
Logging returns these lines, or that any rehearsal has been run.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import secrets
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _entry in (str(SCRIPTS), str(ROOT / "tests")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import test_no_sleep_polling as sleep_scan  # noqa: E402

SCRIPT = SCRIPTS / "m8_routing_log.py"
RELATIVE = "scripts/m8_routing_log.py"
ATTRIBUTION = (
    "# Adapted from Assignment3_local_Gemma_scripts.zip, Hermes/routing_log.sh "
    "(Brightspace, 2026-11-07) - the log filter and table columns follow the instructor's "
    "routing log command."
)
INSTRUCTOR_FILTER = (
    'jsonPayload.kind="route_decision" OR jsonPayload.kind="route_result" '
    'OR jsonPayload.kind="model_call"'
)


def _load() -> Any:
    name = "a3_m8_routing_log_under_test"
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


routing: Any = _load()

GEMMA = "gemma4-a3:e2b-mlx"
# A placeholder model ID for the test doubles, not the deployed cloud model.
CLOUD_MODEL = "cloud-model-double"
# A made-up recording start and the send times of the 4 requests after it.
T0 = datetime(2026, 11, 16, 18, 0, 55, tzinfo=UTC)
SENDS = [T0 + timedelta(seconds=offset) for offset in (75, 140, 280, 390)]
RIDS = ["a1" * 16, "b2" * 16, "c3" * 16, "d4" * 16]


class FakeClock:
    """TEST DOUBLE of ``m8_common.Clock``: moves only when told to; a pause fails the test."""

    def __init__(self, start: datetime = T0) -> None:
        self.moment = start

    def now(self) -> datetime:
        return self.moment

    def monotonic(self) -> float:
        return (self.moment - T0).total_seconds()

    def sleep(self, seconds: float) -> None:
        raise AssertionError("the routing log tool must never pause")


class FakeExecute:
    """TEST DOUBLE of the gcloud call: records the command and returns a fixed answer."""

    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.calls: list[tuple[str, ...]] = []
        self.answer = (returncode, stdout, stderr)

    def __call__(self, argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        self.calls.append(tuple(argv))
        returncode, stdout, stderr = self.answer
        return subprocess.CompletedProcess(list(argv), returncode, stdout, stderr)


def entry(
    kind: str,
    moment: datetime,
    request_id: str,
    *,
    source: str = "api_server",
    target: str = "local",
    reason: str = "simple_task",
    served: str | None = None,
    succeeded: bool | None = None,
) -> dict[str, Any]:
    """One synthetic export entry with the routing proxy's field names (TEST DOUBLE)."""
    return {
        "timestamp": moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "jsonPayload": {
            "ts": moment.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "component": "a3-router",
            "kind": kind,
            "requestId": request_id,
            "source": source,
            "target": target,
            "servedModel": served,
            "reason": reason,
            "succeeded": succeeded,
            "latencyMs": 12,
        },
    }


def turn(
    request_id: str,
    sent: datetime,
    *,
    target: str,
    reason: str,
    served: str,
    source: str = "api_server",
    delay: float = 1.2,
    calls: int = 1,
) -> list[dict[str, Any]]:
    """The lines of one routed turn: a decision, ``calls`` model calls and one result."""
    lines = [
        entry(
            "route_decision",
            sent + timedelta(seconds=delay),
            request_id,
            source=source,
            target=target,
            reason=reason,
        )
    ]
    for index in range(calls):
        lines.append(
            entry(
                "model_call",
                sent + timedelta(seconds=delay + 1 + index),
                request_id,
                source=source,
                target=target,
                reason=reason,
                served=served,
                succeeded=True,
            )
        )
    lines.append(
        entry(
            "route_result",
            sent + timedelta(seconds=delay + 2 + calls),
            request_id,
            source=source,
            target=target,
            reason=reason,
            served=served,
            succeeded=True,
        )
    )
    return lines


class Scenario:
    """A synthetic export of one rehearsal in which every T-ROUTE-18 clause holds (TEST
    DOUBLE), to be broken by each test. Background: a helper call right after request 1,
    one cron-labelled turn and heartbeat lines (another kind)."""

    def __init__(self, calls: int = 1) -> None:
        plan = [
            (RIDS[0], SENDS[0], "local", "simple_task", GEMMA),
            (RIDS[1], SENDS[1], "cloud", "reasoning_heavy", CLOUD_MODEL),
            (RIDS[2], SENDS[2], "cloud", "privacy_sensitive_local_unavailable", CLOUD_MODEL),
            (RIDS[3], SENDS[3], "local", "privacy_sensitive", GEMMA),
        ]
        self.entries: list[dict[str, Any]] = []
        for request_id, sent, target, reason, served in plan:
            self.entries += turn(
                request_id, sent, target=target, reason=reason, served=served, calls=calls
            )
        self.entries += turn(
            "e5" * 16,
            SENDS[0] + timedelta(seconds=14),
            source="auxiliary",
            target="cloud",
            reason="auxiliary_task",
            served=CLOUD_MODEL,
        )
        self.entries += turn(
            "f6" * 16,
            SENDS[2] + timedelta(seconds=30),
            source="cron",
            target="cloud",
            reason="reasoning_heavy",
            served=CLOUD_MODEL,
        )
        heartbeat = entry("heartbeat", SENDS[1] + timedelta(seconds=20), "")
        self.entries.append(heartbeat)

    def payloads(self, request_id: str, kind: str) -> list[dict[str, Any]]:
        return [
            item["jsonPayload"]
            for item in self.entries
            if item["jsonPayload"]["requestId"] == request_id
            and item["jsonPayload"]["kind"] == kind
        ]

    def export(self) -> list[dict[str, Any]]:
        """Newest first, as ``--order=desc`` returns it."""
        return sorted(self.entries, key=lambda item: str(item["timestamp"]), reverse=True)

    def check(self, **options: Any) -> dict[str, Any]:
        requests = routing.load_sends(
            routing.sends_document(SENDS, cloud_model=CLOUD_MODEL),
            local_model=GEMMA,
            cloud_model=CLOUD_MODEL,
        )
        report: dict[str, Any] = routing.check_lines(self.export(), requests, **options)
        return report


def run_main(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    execute: Callable[..., Any] | None = None,
) -> tuple[int, list[str]]:
    printed: list[str] = []
    code = routing.main(
        argv,
        env={} if env is None else env,
        clock=FakeClock(),
        execute=execute,
        echo=printed.append,
    )
    return int(code), printed


class AttributionAndCommandTests(unittest.TestCase):
    def test_the_first_line_is_the_exact_attribution_line(self) -> None:
        source = SCRIPT.read_text(encoding="utf-8")
        first = source.splitlines()[0]
        self.assertEqual(first, ATTRIBUTION)
        self.assertEqual(first.count(" - "), 1)
        # The placeholder project of the instructor's script is not copied (T-INT-01).
        self.assertNotIn("my-" + "a3-project", source)

    def test_the_command_has_the_filter_flags_explicit_tz_and_columns(self) -> None:
        argv = routing.table_argv(routing.Options())
        self.assertEqual(argv[:4], ["gcloud", "logging", "read", INSTRUCTOR_FILTER])
        for flag in ("--freshness=30m", "--order=desc", "--limit=30", "--quiet"):
            self.assertIn(flag, argv)
        self.assertFalse(any(part.startswith("--project") for part in argv))
        projection = next(part for part in argv if part.startswith("--format="))
        self.assertIn('timestamp.date("%H:%M:%S %Z", tz="America/Los_Angeles")', projection)
        fields = re.findall(r"jsonPayload\.(\w+)", projection)
        self.assertEqual(
            fields,
            [
                "kind",
                "requestId",
                "source",
                "target",
                "reason",
                "servedModel",
                "succeeded",
                "latencyMs",
            ],
        )

    def test_no_message_text_field_is_selected(self) -> None:
        line = routing.single_line(routing.table_argv(routing.Options()))
        selected = set(re.findall(r"jsonPayload\.(\w+)", line)) - {"kind"}
        self.assertEqual(selected & routing.TEXT_FIELDS, set())
        for name in ("message", "content", "text", "prompt", "messages"):
            self.assertNotIn(f"jsonPayload.{name}", line)

    def test_the_kinds_are_the_routing_kinds_of_the_proxy(self) -> None:
        self.assertEqual(set(routing.KINDS), {"route_decision", "route_result", "model_call"})
        logs = (ROOT / "src" / "a3_router" / "logs.py").read_text(encoding="utf-8")
        for kind in routing.KINDS:
            self.assertIn(f'"{kind}"', logs)
        for column in routing.COLUMNS[1:]:
            self.assertIn(f'"{column}"', logs)

    def test_two_command_calls_print_identical_text(self) -> None:
        first_code, first = run_main(["command"])
        second_code, second = run_main(["command"])
        default_code, default = run_main([])
        self.assertEqual((first_code, second_code, default_code), (0, 0, 0))
        self.assertEqual(first, second)
        self.assertEqual(first, default)
        single = routing.single_line(routing.table_argv(routing.Options()))
        self.assertIn(single, first)
        self.assertTrue(all(line.isascii() for line in first))

    def test_the_multi_line_form_is_the_same_command(self) -> None:
        argv = routing.table_argv(routing.Options(project="demo-project-1"))
        rows = routing.multi_line(argv)
        self.assertTrue(all(row.endswith(" \\") for row in rows[:-1]))
        joined = " ".join(row.removesuffix(" \\").strip() for row in rows)
        self.assertEqual(joined, routing.single_line(argv))
        self.assertIn("--project=demo-project-1 --freshness=30m --order=desc --limit=30", rows[2])

    def test_project_timezone_limit_and_exclusion_options(self) -> None:
        code, printed = run_main(
            ["command", "--tz", "UTC", "--limit", "40", "--exclude-background"],
            env={"M8_PROJECT": "demo-project-2"},
        )
        self.assertEqual(code, 0)
        text = "\n".join(printed)
        self.assertIn("--project=demo-project-2", text)
        self.assertIn('tz="UTC"', text)
        self.assertIn("--limit=40", text)
        self.assertIn(f'({INSTRUCTOR_FILTER}) AND NOT jsonPayload.source="cron"', text)
        self.assertIn("--limit=200", text)
        self.assertIn("--format='json(timestamp,jsonPayload)'", text)

    def test_the_scope_filter_of_the_m8_tools_goes_in_front(self) -> None:
        options = routing.Options(scope='resource.type="cloud_run_revision"')
        self.assertEqual(
            routing.log_filter(options),
            f'(resource.type="cloud_run_revision") AND ({INSTRUCTOR_FILTER})',
        )
        code, printed = run_main(["command"], env={"M8_LOG_FILTER": "logName:x"})
        self.assertEqual(code, 0)
        self.assertIn(f"'(logName:x) AND ({INSTRUCTOR_FILTER})'", "\n".join(printed))

    def test_a_bad_timezone_project_or_limit_is_refused(self) -> None:
        for argv in (
            ["command", "--tz", "Not/AZone"],
            ["command", "--project", "two words"],
            ["command", "--limit", "0"],
            ["check", "--export", "x", "--sends", "y", "--tz", "Nowhere/Here"],
        ):
            with self.subTest(argv=argv):
                self.assertEqual(run_main(argv)[0], 2)
        self.assertTrue(routing.valid_timezone("America/Los_Angeles"))
        self.assertTrue(routing.valid_timezone("UTC"))
        self.assertFalse(routing.valid_timezone('America/"x'))

    def test_the_procedure_carries_the_commands_the_tool_prints(self) -> None:
        procedure = (ROOT / "deploy" / "m8-video-dry-run.md").read_text(encoding="utf-8")
        plain = routing.Options()
        excluding = routing.Options(exclude_background=True)
        for line in (
            routing.single_line(routing.table_argv(plain)),
            routing.single_line(routing.table_argv(excluding)),
            routing.single_line(routing.export_argv(plain)),
        ):
            with self.subTest(line=line[:60]):
                self.assertIn(line, procedure)


class RunTests(unittest.TestCase):
    def test_run_without_live_runs_nothing(self) -> None:
        execute = FakeExecute()
        code, printed = run_main(["run"], execute=execute)
        self.assertEqual(code, 0)
        self.assertEqual(execute.calls, [])
        self.assertTrue(any("DRY_RUN" in line for line in printed))

    def test_run_is_refused_without_confirm_and_with_dry_run_set(self) -> None:
        execute = FakeExecute()
        self.assertEqual(run_main(["run", "--live"], execute=execute)[0], 2)
        self.assertEqual(run_main(["run", "--live", "--confirm", "routing"], execute=execute)[0], 2)
        code, printed = run_main(
            ["run", "--live", "--confirm", "routing-log"],
            env={"DRY_RUN": "1"},
            execute=execute,
        )
        self.assertEqual(code, 2)
        self.assertTrue(any("DRY_RUN" in line for line in printed))
        self.assertEqual(execute.calls, [])

    def test_a_live_run_runs_the_table_command_once_and_prints_it(self) -> None:
        key = "m8-api-" + secrets.token_hex(12)
        execute = FakeExecute(stdout="TIMESTAMP KIND (table double)\n")
        with tempfile.TemporaryDirectory() as folder:
            code, printed = run_main(
                ["run", "--live", "--confirm", "routing-log", "--out-dir", folder],
                env={"M8_API_KEY": key},
                execute=execute,
            )
            self.assertEqual(code, 0)
            self.assertEqual(execute.calls, [tuple(routing.table_argv(routing.Options()))])
            self.assertIn("TIMESTAMP KIND (table double)", printed)
            files = list(Path(folder).glob("*-run.jsonl"))
            self.assertEqual(len(files), 1)
            records = [json.loads(line) for line in files[0].read_text().splitlines()]
            self.assertEqual([record["kind"] for record in records], ["command"])
            self.assertEqual(records[0]["returncode"], 0)
            self.assertIs(records[0]["mutating"], False)
            self.assertNotIn(key, files[0].read_text())
        self.assertNotIn(key, "\n".join(printed))

    def test_a_failed_gcloud_call_exits_1(self) -> None:
        execute = FakeExecute(returncode=1, stderr="permission denied (double)")
        with tempfile.TemporaryDirectory() as folder:
            code, printed = run_main(
                ["run", "--live", "--confirm", "routing-log", "--out-dir", folder],
                execute=execute,
            )
        self.assertEqual(code, 1)
        self.assertTrue(any("gcloud exit 1" in line for line in printed))


class CheckTests(unittest.TestCase):
    def request(self, report: dict[str, Any], number: int) -> dict[str, Any]:
        found: dict[str, Any] = report["requests"][number - 1]
        return found

    def test_a_correct_export_passes(self) -> None:
        report = Scenario().check()
        self.assertEqual(report["verdict"], "pass", report["checks"])
        self.assertEqual([item["verdict"] for item in report["requests"]], ["pass"] * 4)
        self.assertEqual([item["request_id"] for item in report["requests"]], RIDS)
        self.assertEqual(report["line_count"]["request_lines"], 12)
        self.assertIs(report["line_count"]["fits"], True)
        self.assertIs(report["line_count"]["more_than_24"], False)
        self.assertEqual(report["export"]["order"], "desc")
        self.assertEqual(report["export"]["other_kinds_ignored"], 1)
        self.assertEqual(report["message_text_fields"], [])
        self.assertTrue(any("freshness not checked" in note for note in report["notes"]))
        self.assertIn("America/Los_Angeles", report["operator_checks"][0])
        self.assertIn("desktop clock", report["operator_checks"][0])
        first = self.request(report, 1)
        self.assertAlmostEqual(first["decision_delay_seconds"], 1.2, places=3)
        self.assertEqual(
            [line["kind"] for line in first["lines"]],
            ["route_decision", "model_call", "route_result"],
        )

    def test_the_check_command_reads_files_and_writes_the_verdict(self) -> None:
        scenario = Scenario()
        with tempfile.TemporaryDirectory() as folder:
            export = Path(folder) / "export.json"
            sends = Path(folder) / "sends.json"
            verdict = Path(folder) / "out" / "verdict.json"
            export.write_text(json.dumps(scenario.export()), encoding="utf-8")
            sends.write_text(json.dumps(routing.sends_document(SENDS)), encoding="utf-8")
            as_of = SENDS[3] + timedelta(seconds=120)
            argv = ["check", "--export", str(export), "--sends", str(sends)]
            self.assertEqual(run_main(argv)[0], 2)  # the cloud model ID is needed
            code, printed = run_main(
                [
                    *argv,
                    "--cloud-model",
                    CLOUD_MODEL,
                    "--as-of",
                    as_of.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "--out",
                    str(verdict),
                ]
            )
            self.assertEqual(code, 0, printed)
            report = json.loads("\n".join(printed))
            self.assertEqual(report["verdict"], "pass")
            self.assertEqual(report["checks"]["freshness_30m"], "pass")
            self.assertEqual(json.loads(verdict.read_text(encoding="utf-8")), report)
            export.write_text("{not json", encoding="utf-8")
            self.assertEqual(run_main([*argv, "--cloud-model", CLOUD_MODEL])[0], 2)

    def test_a_missing_route_result_fails(self) -> None:
        scenario = Scenario()
        scenario.entries = [
            item
            for item in scenario.entries
            if not (
                item["jsonPayload"]["requestId"] == RIDS[1]
                and item["jsonPayload"]["kind"] == "route_result"
            )
        ]
        report = scenario.check()
        second = self.request(report, 2)
        self.assertEqual(second["checks"]["one_route_result"], "fail")
        self.assertEqual(second["verdict"], "fail")
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(self.request(report, 1)["verdict"], "pass")

    def test_two_route_results_fail(self) -> None:
        scenario = Scenario()
        extra = entry(
            "route_result",
            SENDS[2] + timedelta(seconds=9),
            RIDS[2],
            target="cloud",
            reason="privacy_sensitive_local_unavailable",
            served=CLOUD_MODEL,
            succeeded=True,
        )
        scenario.entries.append(extra)
        report = scenario.check()
        third = self.request(report, 3)
        self.assertEqual(third["checks"]["one_route_result"], "fail")
        self.assertIn("2 route_result lines with the requestId (1 expected)", third["findings"])
        self.assertEqual(report["verdict"], "fail")

    def test_a_wrong_served_model_fails(self) -> None:
        scenario = Scenario()
        for payload in scenario.payloads(RIDS[3], "model_call"):
            payload["servedModel"] = "gemma4:e2b"
        report = scenario.check()
        fourth = self.request(report, 4)
        self.assertEqual(fourth["checks"]["served_model"], "fail")
        self.assertEqual(report["verdict"], "fail")

    def test_a_route_decision_6_s_after_the_send_fails(self) -> None:
        scenario = Scenario()
        scenario.entries = [
            item for item in scenario.entries if item["jsonPayload"]["requestId"] != RIDS[0]
        ]
        scenario.entries += turn(
            RIDS[0], SENDS[0], target="local", reason="simple_task", served=GEMMA, delay=6.0
        )
        report = scenario.check()
        first = self.request(report, 1)
        self.assertEqual(first["checks"]["one_route_decision_within_5_s"], "fail")
        self.assertIn("+6.0 s", first["findings"][0])
        self.assertEqual(report["verdict"], "fail")

    def test_a_route_decision_5_s_after_the_send_passes(self) -> None:
        scenario = Scenario()
        scenario.entries = [
            item for item in scenario.entries if item["jsonPayload"]["requestId"] != RIDS[0]
        ]
        scenario.entries += turn(
            RIDS[0], SENDS[0], target="local", reason="simple_task", served=GEMMA, delay=5.0
        )
        self.assertEqual(scenario.check()["verdict"], "pass")

    def test_a_wrong_reason_for_request_3_fails(self) -> None:
        scenario = Scenario()
        for kind in ("route_decision", "model_call", "route_result"):
            for payload in scenario.payloads(RIDS[2], kind):
                payload["reason"] = "reasoning_heavy"
        report = scenario.check()
        third = self.request(report, 3)
        self.assertEqual(third["checks"]["reason"], "fail")
        self.assertEqual(report["verdict"], "fail")
        # Requests 1, 2 and 4 have no fixed reason; the reason seen is still reported.
        self.assertNotIn("reason", self.request(report, 1)["checks"])
        self.assertEqual(self.request(report, 1)["reason_seen"], "simple_task")

    def test_succeeded_false_fails(self) -> None:
        scenario = Scenario()
        scenario.payloads(RIDS[1], "model_call")[0]["succeeded"] = False
        report = scenario.check()
        second = self.request(report, 2)
        self.assertEqual(second["checks"]["succeeded_true"], "fail")
        self.assertEqual(report["verdict"], "fail")

    def test_a_failed_local_attempt_before_the_cloud_answer_fails(self) -> None:
        scenario = Scenario()
        failed = entry(
            "model_call",
            SENDS[2] + timedelta(seconds=1.5),
            RIDS[2],
            target="local",
            reason="privacy_sensitive",
            served=None,
            succeeded=False,
        )
        scenario.entries.append(failed)
        third = self.request(scenario.check(), 3)
        self.assertEqual(third["checks"]["succeeded_true"], "fail")
        self.assertEqual(third["checks"]["route"], "fail")

    def test_a_wrong_route_fails(self) -> None:
        scenario = Scenario()
        for kind in ("route_decision", "model_call", "route_result"):
            for payload in scenario.payloads(RIDS[0], kind):
                payload["target"] = "cloud"
        self.assertEqual(self.request(scenario.check(), 1)["checks"]["route"], "fail")

    def test_lines_out_of_time_order_fail(self) -> None:
        scenario = Scenario()
        for item in scenario.entries:
            payload = item["jsonPayload"]
            if payload["requestId"] == RIDS[1] and payload["kind"] == "route_result":
                item["timestamp"] = (SENDS[1] + timedelta(seconds=1.5)).strftime(
                    "%Y-%m-%dT%H:%M:%S.%fZ"
                )
        second = self.request(scenario.check(), 2)
        self.assertEqual(second["checks"]["time_order"], "fail")

    def test_an_export_that_is_not_sorted_fails(self) -> None:
        scenario = Scenario()
        export = scenario.export()
        export[0], export[-1] = export[-1], export[0]
        requests = routing.load_sends(
            routing.sends_document(SENDS), local_model=GEMMA, cloud_model=CLOUD_MODEL
        )
        report = routing.check_lines(export, requests)
        self.assertEqual(report["export"]["order"], "unordered")
        self.assertEqual(report["checks"]["export_in_time_order"], "fail")

    def test_a_helper_call_near_a_send_is_not_taken_for_the_request(self) -> None:
        scenario = Scenario()
        scenario.entries += turn(
            "a7" * 16,
            SENDS[0],
            source="auxiliary",
            target="cloud",
            reason="auxiliary_task",
            served=CLOUD_MODEL,
            delay=2.0,
        )
        report = scenario.check()
        self.assertEqual(self.request(report, 1)["request_id"], RIDS[0])
        self.assertEqual(report["verdict"], "pass")

    def test_two_user_decisions_within_5_s_fail(self) -> None:
        scenario = Scenario()
        scenario.entries += turn(
            "a8" * 16, SENDS[0], target="local", reason="simple_task", served=GEMMA, delay=3.0
        )
        first = self.request(scenario.check(), 1)
        self.assertEqual(first["checks"]["one_route_decision_within_5_s"], "fail")
        self.assertEqual(first["request_id"], RIDS[0])

    def test_background_lines_count_against_the_row_limit(self) -> None:
        scenario = Scenario()
        for index in range(6):
            scenario.entries += turn(
                f"{index:02d}" * 16,
                SENDS[3] + timedelta(seconds=20 + index),
                source="cron",
                target="cloud",
                reason="reasoning_heavy",
                served=CLOUD_MODEL,
            )
        report = scenario.check()
        line_count = report["line_count"]
        # 12 request lines, 3 helper lines and 3 + 18 cron lines are newer than the oldest
        # request line: 36 rows are needed for all 4 requests.
        self.assertEqual(line_count["rows_needed"], 36)
        self.assertEqual(line_count["background_lines_among_them"], 24)
        self.assertIs(line_count["fits"], False)
        self.assertEqual(report["checks"]["fits_row_limit"], "fail")
        self.assertEqual(report["verdict"], "fail")
        excluded = scenario.check(exclude_background=True)
        self.assertEqual(excluded["line_count"]["rows_needed"], 15)
        self.assertEqual(excluded["verdict"], "pass")
        wider = scenario.check(limit=36)
        self.assertEqual(wider["verdict"], "pass")

    def test_more_than_24_request_lines_need_the_cron_exclusion(self) -> None:
        scenario = Scenario(calls=6)
        report = scenario.check(limit=60)
        self.assertEqual(report["line_count"]["request_lines"], 32)
        self.assertIs(report["line_count"]["more_than_24"], True)
        self.assertEqual(report["checks"]["cron_excluded_when_over_24_lines"], "fail")
        self.assertEqual(report["verdict"], "fail")
        excluded = scenario.check(limit=60, exclude_background=True)
        self.assertEqual(excluded["checks"]["cron_excluded_when_over_24_lines"], "pass")
        self.assertEqual(excluded["verdict"], "pass")

    def test_as_of_leaves_out_later_lines_and_checks_the_freshness(self) -> None:
        scenario = Scenario()
        scenario.entries += turn(
            "b9" * 16,
            SENDS[3] + timedelta(minutes=10),
            target="cloud",
            reason="reasoning_heavy",
            served=CLOUD_MODEL,
        )
        table_time = SENDS[3] + timedelta(seconds=60)
        report = scenario.check(as_of=table_time)
        self.assertEqual(report["checks"]["freshness_30m"], "pass")
        self.assertEqual(report["line_count"]["rows_needed"], 18)
        late = scenario.check(as_of=SENDS[0] + timedelta(minutes=31))
        self.assertEqual(late["checks"]["freshness_30m"], "fail")
        early = scenario.check(as_of=SENDS[3] - timedelta(seconds=5))
        self.assertEqual(early["checks"]["fits_row_limit"], "fail")

    def test_a_message_text_field_is_reported_by_name_only(self) -> None:
        scenario = Scenario()
        words = "words-" + secrets.token_hex(6)
        scenario.payloads(RIDS[1], "route_decision")[0]["content"] = words
        report = scenario.check()
        self.assertEqual(report["message_text_fields"], ["content"])
        self.assertEqual(report["checks"]["no_message_text_fields"], "fail")
        self.assertNotIn(words, json.dumps(report))

    def test_requests_out_of_order_fail(self) -> None:
        scenario = Scenario()
        times: list[datetime | None] = [SENDS[1], SENDS[0], SENDS[2], SENDS[3]]
        requests = routing.load_sends(
            routing.sends_document(times), local_model=GEMMA, cloud_model=CLOUD_MODEL
        )
        report = routing.check_lines(scenario.export(), requests)
        self.assertEqual(report["checks"]["requests_in_order"], "fail")
        self.assertEqual(report["verdict"], "fail")


class SendsFileTests(unittest.TestCase):
    def test_the_template_is_synthetic_and_loads_with_the_defaults(self) -> None:
        code, printed = run_main(["sends-template"])
        self.assertEqual(code, 0)
        document = json.loads("\n".join(printed))
        self.assertIn("Synthetic", document["note"])
        requests = routing.load_sends(document, local_model=GEMMA, cloud_model=CLOUD_MODEL)
        self.assertEqual([item.target for item in requests], ["local", "cloud", "cloud", "local"])
        self.assertEqual([item.step for item in requests], [4, 5, 7, 9])
        self.assertEqual(
            [item.served_model for item in requests], [GEMMA, CLOUD_MODEL, CLOUD_MODEL, GEMMA]
        )
        self.assertEqual(
            [item.reason for item in requests],
            [None, None, "privacy_sensitive_local_unavailable", None],
        )
        again = run_main(["sends-template"])[1]
        self.assertEqual(printed, again)

    def test_the_cloud_model_must_be_given(self) -> None:
        document = routing.sends_template()
        with self.assertRaises(routing.InputError):
            routing.load_sends(document, local_model=GEMMA, cloud_model="")
        document["requests"][1]["expected_served_model"] = CLOUD_MODEL
        document["requests"][2]["expected_served_model"] = CLOUD_MODEL
        requests = routing.load_sends(document, local_model=GEMMA, cloud_model="")
        self.assertEqual(requests[1].served_model, CLOUD_MODEL)

    def test_a_short_list_a_missing_time_or_a_bad_target_is_an_input_error(self) -> None:
        template = routing.sends_template(cloud_model=CLOUD_MODEL)
        cases: list[Any] = [
            {"requests": template["requests"][:3]},
            {"requests": [*template["requests"][:3], {"label": "x"}]},
            {"requests": [*template["requests"][:3], {"sent_utc": "18:07:00"}]},
            {
                "requests": [
                    *template["requests"][:3],
                    {**template["requests"][3], "expected_target": "held"},
                ]
            },
            "not a list",
        ]
        for data in cases:
            with self.subTest(data=data):
                with self.assertRaises(routing.InputError):
                    routing.load_sends(data, local_model=GEMMA, cloud_model=CLOUD_MODEL)

    def test_a_bare_list_and_an_explicit_null_reason_are_accepted(self) -> None:
        items = routing.sends_template(cloud_model=CLOUD_MODEL)["requests"]
        items[2]["expected_reason"] = None
        requests = routing.load_sends(items, local_model=GEMMA, cloud_model="")
        self.assertIsNone(requests[2].reason)
        del items[2]["expected_reason"]
        requests = routing.load_sends(items, local_model=GEMMA, cloud_model="")
        self.assertEqual(requests[2].reason, "privacy_sensitive_local_unavailable")


class NoWaitingTests(unittest.TestCase):
    """The tool never waits inside a loop, and never pauses at all (it is read-only)."""

    def source(self) -> str:
        return SCRIPT.read_text(encoding="utf-8")

    def test_the_repository_scanner_finds_nothing(self) -> None:
        self.assertEqual(
            [str(item) for item in sleep_scan.scan_source(RELATIVE, self.source())], []
        )

    def test_nothing_is_found_with_settle_counted_as_a_sleep(self) -> None:
        tree = ast.parse(self.source(), RELATIVE)
        aliases = sleep_scan.name_aliases(tree)
        aliases["settle"] = "sleep"
        scanner = sleep_scan.LoopScanner(
            RELATIVE, aliases, sleep_scan.blocking_helpers(tree, aliases)
        )
        scanner.visit(tree)
        self.assertEqual([str(item) for item in scanner.findings], [])

    def test_no_pause_is_called_anywhere(self) -> None:
        tree = ast.parse(self.source(), RELATIVE)
        called = {
            sleep_scan.callee_name(node.func, {})
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
        }
        self.assertEqual(called & {"sleep", "settle", "wait", "wait_for", "select"}, set())

    def test_the_script_and_this_test_are_ascii(self) -> None:
        self.assertTrue(SCRIPT.read_bytes().isascii())
        self.assertTrue(Path(__file__).read_bytes().isascii())


if __name__ == "__main__":
    unittest.main()
