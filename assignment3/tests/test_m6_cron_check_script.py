"""Offline tests of the pure parts of ``scripts/m6_cron_check.py`` (the M6 cron check).

Nothing here starts Hermes, a broker, the operator or a model. The only server used is the
check's own ``DummyModel``, a TEST DOUBLE on 127.0.0.1. The Hermes databases, output
documents, log lines and ledger records below are synthetic rows written here with the
column names and formats of the pinned Hermes (v0.22.7) and of the plugin specification,
so these tests show what the check computes from such evidence, not that the veto path
holds on Hermes: that is what a real run of the check shows. Secret-like values are
assembled at run time.
"""

from __future__ import annotations

import base64
import contextlib
import importlib
import importlib.util
import inspect
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import urllib.request
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / "src"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

SCRIPT = ROOT / "scripts" / "m6_cron_check.py"
DOC = ROOT / "deploy" / "m6-cron-check-run.md"
ZONE = ZoneInfo("America/Los_Angeles")


def _load() -> Any:
    name = "a3_m6_cron_check_under_test"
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


check: Any = _load()

BRIEFING_ID = "aaaaaaaaaaa1"
RECAP_ID = "bbbbbbbbbbb2"
WATCHER_ID = "ccccccccccc3"
JOBS = {BRIEFING_ID: "a3-briefing", RECAP_ID: "a3-recap", WATCHER_ID: "a3-watcher"}
FUNCTION = "a3_assistant.proactive.run_job"
# 2026-11-14 17:00:00 in Los Angeles (01:00 UTC on the 15th): the fixed clock of the tests.
T0 = datetime(2026, 11, 14, 17, 0, tzinfo=ZONE).timestamp()


def _local(seconds: float) -> str:
    """A Hermes execution time stamp: ISO text with the offset of the profile zone."""
    return datetime.fromtimestamp(seconds, ZONE).isoformat()


def _instant(seconds: float) -> str:
    """A Hermes scheduled instant: ISO text in UTC."""
    return datetime.fromtimestamp(seconds, UTC).isoformat()


def _execution(
    execution_id: str,
    job_id: str,
    claimed: float,
    *,
    slot: float | None,
    seconds: float = 1.0,
    status: str = "completed",
) -> dict[str, Any]:
    """One row of cron/executions.db with the Hermes column names."""
    return {
        "id": execution_id,
        "job_id": job_id,
        "source": "builtin",
        "process_id": "p" * 32,
        "pid": 4242,
        "process_started_at": 1,
        "status": status,
        "handoff_pending": 0,
        "handoff_started_at": None,
        "claimed_at": _local(claimed),
        "started_at": _local(claimed + 0.02),
        "finished_at": _local(claimed + 0.02 + seconds),
        "error": None,
        "delivery_outcome": "suppressed",
        "scheduled_instant": _instant(slot) if slot is not None else None,
        "progress_at": None,
    }


def _plugin_line(
    execution_id: str, job: str, trigger: str, outcome: str, **extra: Any
) -> dict[str, Any]:
    line: dict[str, Any] = {
        "ts": "2026-11-15T01:00:00.000Z",
        "component": "a3-proactive",
        "kind": "job_run",
        "job": job,
        "source": "cron",
        "trigger": trigger,
        "executionId": execution_id,
        "outcome": outcome,
        "items": 1,
        "markerDecision": "deliver_degraded",
        "latencyMs": 40,
        "function": FUNCTION,
    }
    line.update(extra)
    return line


def _activity(execution_id: str, job: str, trigger: str) -> dict[str, Any]:
    return {
        "v": 1,
        "kind": "job_run",
        "job": job,
        "trigger": trigger,
        "execution_id": execution_id,
        "source": "cron",
        "operator_path": "api_jobs_run" if trigger == "run_now" else "",
        "outcome": "delivered",
        "items": 1,
    }


class Scenario:
    """A whole synthetic run in which everything went right, to be broken by each test."""

    def __init__(self) -> None:
        self.slot = T0 + 180.0
        self.poll_slots = [T0 + 60.0, T0 + 120.0, T0 + 180.0, T0 + 240.0]
        now = datetime.fromtimestamp(T0 - 30.0, ZONE)
        self.items = check.base_items(now)
        poll1_started = datetime.fromtimestamp(self.poll_slots[0] + 48.02, UTC)
        self.lead = check.lead_event(poll1_started)
        self.urgent = check.second_urgent_mail(
            datetime.fromtimestamp(self.poll_slots[1] + 55, ZONE)
        )
        self.items += [self.lead, self.urgent]
        self.changes: list[dict[str, Any]] = [
            {"version": 1, "for_poll": 1, "written_epoch": T0 - 30.0, "summary": "base"},
            {"version": 2, "for_poll": 2, "written_epoch": self.poll_slots[0] + 52.0},
            {"version": 3, "for_poll": 3, "written_epoch": self.poll_slots[1] + 52.0},
        ]
        # The scheduler started just before T0 + 48: its first tick ran the briefing's run-now
        # request, made before it (the best case). The recap's request is made right after
        # poll 3 was claimed and runs in the tick of poll 4 (about the worst case).
        self.scheduler_started = T0 + 47.9
        self.executions = [
            _execution("e-now-b", BRIEFING_ID, T0 + 48.0, slot=None),
            _execution("e-sched-b", BRIEFING_ID, self.slot + 48.0, slot=self.slot),
        ]
        for index, slot in enumerate(self.poll_slots, start=1):
            self.executions.append(_execution(f"e-w{index}", WATCHER_ID, slot + 48.0, slot=slot))
        self.executions.append(
            _execution("e-now-r", RECAP_ID, self.poll_slots[3] + 48.01, slot=None)
        )
        briefing = (
            "Briefing for Sat Nov 14\n- Calendar: 20:00-20:45 Project Lanternfish sync\n"
            "- Weather: not available - the forecast service did not answer\n"
            "- News: not available - the search service did not answer"
        )
        recap = "Recap for Sat Nov 14\n- Handled today: none\n- Proactive: briefing at 17:00"
        self.alerts: dict[int, list[tuple[str, str | None, str, str]]] = {
            1: [
                ("alert", "urgent_mail", "mail-m6-urgent-1", "Urgent mail from Wren Okafor"),
                ("new_event", None, "m6-new-1|2026-11-15T18:00:00Z", "New event: Seminar"),
                ("new_event", None, "m6-today-1|2026-11-15T04:00:00Z", "New event: Sync"),
            ],
            2: [("new_event", None, "m6-lead-1|2026-11-15T01:32:28Z", "New event: Review")],
            3: [
                ("alert", "urgent_mail", "mail-m6-urgent-2", "Urgent mail from Facilities"),
                ("alert", "meeting", "m6-lead-1|2026-11-15T01:32:28Z", "Meeting at 17:32"),
            ],
        }
        self.responses: dict[str, str] = {
            "e-now-b": briefing,
            "e-now-r": recap,
            "e-sched-b": briefing,
            "e-w4": "[SILENT] Nothing new to report since the last check.",
        }
        self.deliveries: list[dict[str, Any]] = [
            {"kind": "briefing", "execution_id": "e-now-b", "text": briefing},
            {"kind": "recap", "execution_id": "e-now-r", "text": recap},
            {"kind": "briefing", "execution_id": "e-sched-b", "text": briefing},
        ]
        for poll, rows in self.alerts.items():
            lines = []
            for kind, alert_kind, key, text in rows:
                record: dict[str, Any] = {
                    "kind": kind,
                    "execution_id": f"e-w{poll}",
                    "event_key": key,
                    "title": text,
                }
                if alert_kind:
                    record["alert_kind"] = alert_kind
                    # The ledger keeps the text of an alert, not of a new event.
                    record["text"] = text
                self.deliveries.append(record)
                lines.append(text)
            self.responses[f"e-w{poll}"] = "Watcher\n" + "\n".join(lines)
        self.activity = [
            _activity("e-now-b", "a3-briefing", "run_now"),
            _activity("e-now-r", "a3-recap", "run_now"),
            _activity("e-sched-b", "a3-briefing", "schedule"),
        ] + [_activity(f"e-w{i}", "a3-watcher", "schedule") for i in range(1, 5)]
        self.plugin_lines = [
            _plugin_line("e-now-b", "a3-briefing", "run_now", "delivered"),
            _plugin_line("e-now-r", "a3-recap", "run_now", "delivered"),
            _plugin_line("e-sched-b", "a3-briefing", "schedule", "delivered"),
        ] + [
            _plugin_line(f"e-w{i}", "a3-watcher", "schedule", "silent" if i == 4 else "delivered")
            for i in range(1, 5)
        ]
        self.skip_lines = [{"job_id": WATCHER_ID, "wall": self.poll_slots[3] + 49.0}]
        self.model_records = [
            {"method": "GET", "path": "/api/v1/models", "wall": self.poll_slots[0] + 48.5}
        ]
        self.run_now = [
            {
                "job": "a3-briefing",
                "post_epoch": T0 + 5.0,
                "post_utc": "x",
                "http_status": 202,
                "reply_status": "enqueued",
            },
            {
                "job": "a3-recap",
                "post_epoch": self.poll_slots[2] + 48.5,
                "post_utc": "x",
                "http_status": 202,
                "reply_status": "enqueued",
            },
        ]
        self.operator_lines = [
            {"component": "a3-operator", "kind": "run_now", "job": "a3-briefing"},
            {"component": "a3-operator", "kind": "run_now", "job": "a3-recap"},
        ]
        self.registration = {"idempotent": True, "checks": {"first_created_three_jobs": True}}
        self.switch = {"ok": True, "checks": {"every_job_delivers_locally": True}}
        self.broker: dict[str, Any] = {"fake_google": {"send_requests": 0, "drafts_saved": 0}}
        self.delivery_delay = 1.5

    def outputs(self) -> dict[str, list[dict[str, Any]]]:
        found: dict[str, list[dict[str, Any]]] = {job_id: [] for job_id in JOBS}
        for row in self.executions:
            finished = check.epoch(row["finished_at"])
            response = self.responses.get(row["id"], "Answer")
            found[row["job_id"]].append(
                {
                    "name": f"{row['id']}.md",
                    "wall": finished - 0.5 + (self.delivery_delay - 1.5),
                    "response": response,
                }
            )
        return found

    def evidence(self) -> Any:
        ledger = {"deliveries": self.deliveries, "activity": self.activity}
        runs = check.build_runs(
            self.executions,
            JOBS,
            plugin_lines=self.plugin_lines,
            outputs=self.outputs(),
            deliveries=None,
            skip_lines=self.skip_lines,
            model_records=self.model_records,
            ledger=ledger,
        )
        polls = check.watcher_polls(runs, self.changes, self.items, self.executions)
        return check.Evidence(
            runs=runs,
            polls=polls,
            run_now=self.run_now,
            registration=self.registration,
            switch=self.switch,
            ledger=ledger,
            broker=self.broker,
            operator_lines=self.operator_lines,
            briefing_slot_epoch=self.slot,
            items=self.items,
            scheduler_started_epoch=self.scheduler_started,
        )

    def verdicts(self) -> dict[str, Any]:
        result: dict[str, Any] = check.compute_verdicts(self.evidence())
        return result


class VerdictTests(unittest.TestCase):
    def test_a_run_in_which_everything_holds_passes_every_verdict(self) -> None:
        verdicts = Scenario().verdicts()
        failed = {name: item for name, item in verdicts.items() if item["pass"] is not True}
        self.assertEqual(failed, {})
        self.assertEqual(check.exit_status_for(verdicts), (check.EXIT_OK, []))
        self.assertEqual(len(verdicts), len(check.VERDICTS))
        for item in verdicts.values():
            self.assertTrue(item["rule"])
            self.assertIn(item["gating"], (True, False))

    def test_a_model_request_inside_a_run_fails_the_zero_model_calls_verdict(self) -> None:
        scenario = Scenario()
        scenario.model_records.append(
            {
                "method": "POST",
                "path": "/v1/chat/completions",
                "wall": scenario.poll_slots[3] + 48.5,
            }
        )
        verdicts = scenario.verdicts()
        item = verdicts["zero_model_calls_in_proactive_runs"]
        self.assertIs(item["pass"], False)
        counts = {row["execution_id"]: row["inference_requests"] for row in item["detail"]["runs"]}
        self.assertEqual(counts["e-w4"], 1)
        self.assertEqual(counts["e-w1"], 0)
        self.assertIs(verdicts["no_change_poll_is_silent"]["pass"], False)
        code, reasons = check.exit_status_for(verdicts)
        self.assertEqual(code, check.EXIT_VERDICT_FALSE)
        self.assertIn("false: zero_model_calls_in_proactive_runs", reasons)

    def test_a_metadata_lookup_is_no_model_call(self) -> None:
        scenario = Scenario()
        verdicts = scenario.verdicts()
        rows = verdicts["zero_model_calls_in_proactive_runs"]["detail"]["runs"]
        self.assertEqual({row["execution_id"]: row["metadata_requests"] for row in rows}["e-w1"], 1)
        self.assertIs(verdicts["zero_model_calls_in_proactive_runs"]["pass"], True)

    def test_the_dummy_reply_is_a_model_call_even_without_a_counted_request(self) -> None:
        scenario = Scenario()
        scenario.responses["e-now-r"] = check.DUMMY_REPLY
        verdicts = scenario.verdicts()
        self.assertIs(verdicts["zero_model_calls_in_proactive_runs"]["pass"], False)

    def test_a_trigger_that_does_not_match_the_scheduled_instant_fails(self) -> None:
        scenario = Scenario()
        scenario.plugin_lines[0] = _plugin_line("e-now-b", "a3-briefing", "schedule", "delivered")
        item = scenario.verdicts()["every_run_has_source_cron_and_matching_trigger"]
        self.assertIs(item["pass"], False)
        bad = [row["execution_id"] for row in item["detail"]["runs"] if not row["ok"]]
        self.assertEqual(bad, ["e-now-b"])

    def test_a_missing_activity_record_or_operator_path_fails_the_trigger_verdict(self) -> None:
        scenario = Scenario()
        scenario.activity = [row for row in scenario.activity if row["execution_id"] != "e-w2"]
        self.assertIs(
            scenario.verdicts()["every_run_has_source_cron_and_matching_trigger"]["pass"], False
        )
        scenario = Scenario()
        scenario.activity[1]["operator_path"] = ""
        self.assertIs(
            scenario.verdicts()["every_run_has_source_cron_and_matching_trigger"]["pass"], False
        )

    def test_a_scheduled_run_may_leave_the_operator_path_out(self) -> None:
        scenario = Scenario()
        del scenario.activity[2]["operator_path"]
        self.assertIs(
            scenario.verdicts()["every_run_has_source_cron_and_matching_trigger"]["pass"], True
        )

    def test_two_job_functions_fail_and_a_missing_one_fails_too(self) -> None:
        scenario = Scenario()
        scenario.plugin_lines[2]["function"] = "a3_assistant.proactive.other_job"
        self.assertIs(scenario.verdicts()["same_job_function_for_both_triggers"]["pass"], False)
        scenario = Scenario()
        del scenario.plugin_lines[1]["function"]
        self.assertIs(scenario.verdicts()["same_job_function_for_both_triggers"]["pass"], False)

    def test_another_field_name_for_the_function_is_read(self) -> None:
        scenario = Scenario()
        for line in scenario.plugin_lines:
            line["jobFunction"] = line.pop("function")
        self.assertIs(scenario.verdicts()["same_job_function_for_both_triggers"]["pass"], True)

    def test_the_same_function_is_not_shown_without_a_run_of_each_trigger(self) -> None:
        scenario = Scenario()
        scenario.executions = [row for row in scenario.executions if row["scheduled_instant"]]
        self.assertIsNone(scenario.verdicts()["same_job_function_for_both_triggers"]["pass"])

    def test_a_ledger_text_that_differs_from_the_delivered_text_fails(self) -> None:
        scenario = Scenario()
        scenario.deliveries[1]["text"] = "Recap for another day"
        item = scenario.verdicts()["delivered_text_equals_ledger_text"]
        self.assertIs(item["pass"], False)
        scenario = Scenario()
        scenario.deliveries[-1]["text"] = "An alert line that the message does not hold"
        self.assertIs(scenario.verdicts()["delivered_text_equals_ledger_text"]["pass"], False)

    def test_white_space_at_the_ends_is_not_a_difference(self) -> None:
        scenario = Scenario()
        scenario.deliveries[0]["text"] = scenario.deliveries[0]["text"] + "\n"
        item = scenario.verdicts()["delivered_text_equals_ledger_text"]
        self.assertIs(item["pass"], True)
        exact = {row["execution_id"]: row["exactly_equal"] for row in item["detail"]["records"]}
        self.assertFalse(exact["e-now-b"])

    def test_a_delivering_run_without_a_ledger_record_fails(self) -> None:
        scenario = Scenario()
        scenario.deliveries = [
            row for row in scenario.deliveries if row["execution_id"] != "e-now-r"
        ]
        item = scenario.verdicts()["delivered_text_equals_ledger_text"]
        self.assertIs(item["pass"], False)
        self.assertEqual(item["detail"]["delivering_runs_without_a_ledger_record"], ["e-now-r"])

    def test_a_skipped_slot_fails_the_consecutive_polls(self) -> None:
        scenario = Scenario()
        scenario.poll_slots[2] = T0 + 240.0
        scenario.poll_slots[3] = T0 + 300.0
        scenario.executions = [r for r in scenario.executions if not r["id"].startswith("e-w")]
        for index, slot in enumerate(scenario.poll_slots, start=1):
            scenario.executions.append(
                _execution(f"e-w{index}", WATCHER_ID, slot + 48.0, slot=slot)
            )
        scenario.skip_lines = [{"job_id": WATCHER_ID, "wall": scenario.poll_slots[3] + 49.0}]
        item = scenario.verdicts()["three_consecutive_change_polls"]
        self.assertIs(item["pass"], False)
        self.assertEqual(
            [row["slots_skipped_before"] for row in item["detail"]["polls"]], [None, 0, 1]
        )

    def test_a_missed_row_between_polls_fails_the_consecutive_polls(self) -> None:
        scenario = Scenario()
        missed = _execution("e-missed", WATCHER_ID, T0 + 100.0, slot=T0 + 90.0, status="missed")
        scenario.executions.append(missed)
        polls = scenario.verdicts()["three_consecutive_change_polls"]
        self.assertIs(polls["pass"], False)
        self.assertEqual(polls["detail"]["polls"][1]["missed_rows_before"], 1)

    def test_a_change_written_after_the_poll_started_fails(self) -> None:
        scenario = Scenario()
        scenario.changes[2]["written_epoch"] = scenario.poll_slots[2] + 50.0
        item = scenario.verdicts()["three_consecutive_change_polls"]
        self.assertIs(item["pass"], False)
        self.assertIs(item["detail"]["polls"][2]["change_written_before_start"], False)

    def test_a_change_poll_whose_records_miss_the_added_item_fails(self) -> None:
        scenario = Scenario()
        scenario.deliveries = [
            row for row in scenario.deliveries if row.get("event_key") != "mail-m6-urgent-2"
        ]
        self.assertIs(scenario.verdicts()["three_consecutive_change_polls"]["pass"], False)

    def test_fewer_than_three_polls_fail_once_the_watcher_ran(self) -> None:
        scenario = Scenario()
        scenario.executions = [r for r in scenario.executions if r["id"] not in ("e-w3", "e-w4")]
        verdicts = scenario.verdicts()
        self.assertIs(verdicts["three_consecutive_change_polls"]["pass"], False)
        self.assertIsNone(verdicts["no_change_poll_is_silent"]["pass"])

    def test_a_delivered_fourth_poll_is_not_silent(self) -> None:
        scenario = Scenario()
        scenario.responses["e-w4"] = "Watcher\nNew event: something"
        scenario.skip_lines = []
        item = scenario.verdicts()["no_change_poll_is_silent"]
        self.assertIs(item["pass"], False)
        self.assertIs(item["detail"]["checks"]["hermes_logged_silent_skip"], False)
        self.assertIs(item["detail"]["checks"]["reply_is_silent"], False)

    def test_a_queued_delivery_of_the_fourth_poll_fails(self) -> None:
        scenario = Scenario()
        evidence = scenario.evidence()
        for run in evidence.runs:
            if run["execution_id"] == "e-w4":
                run["deliveries_db_row"] = "delivered"
        item = check.verdict_quiet_poll(evidence)
        self.assertIs(item["pass"], False)

    def test_the_first_poll_must_report_every_item_that_existed(self) -> None:
        scenario = Scenario()
        scenario.deliveries = [
            row for row in scenario.deliveries if row.get("event_key") != "mail-m6-urgent-1"
        ]
        item = scenario.verdicts()["first_poll_reports_existing_items"]
        self.assertIs(item["pass"], False)
        missing = [row["item_id"] for row in item["detail"]["items"] if not row["found"]]
        self.assertEqual(missing, ["m6-urgent-1"])

    def test_run_now_needs_the_operator_answer_its_log_line_and_one_run(self) -> None:
        scenario = Scenario()
        scenario.run_now[0]["http_status"] = 503
        self.assertIs(scenario.verdicts()["run_now_through_operator"]["pass"], False)
        scenario = Scenario()
        scenario.operator_lines = scenario.operator_lines[:1]
        self.assertIs(scenario.verdicts()["run_now_through_operator"]["pass"], False)
        scenario = Scenario()
        scenario.executions.append(_execution("e-now-b2", BRIEFING_ID, T0 + 108.0, slot=None))
        item = scenario.verdicts()["run_now_through_operator"]
        self.assertIs(item["pass"], False)
        self.assertEqual(item["detail"]["jobs"][0]["run_now_executions_after_the_post"], 2)

    def test_run_now_is_not_shown_without_both_requests(self) -> None:
        scenario = Scenario()
        scenario.run_now = scenario.run_now[:1]
        self.assertIsNone(scenario.verdicts()["run_now_through_operator"]["pass"])

    def test_latency_is_informational_and_compared_with_120_seconds(self) -> None:
        scenario = Scenario()
        verdicts = scenario.verdicts()
        rows = verdicts["run_now_latency_within_120s"]["detail"]["jobs"]
        self.assertTrue(all(row["within_120_s"] for row in rows))
        self.assertAlmostEqual(rows[0]["post_to_delivery_seconds"], 43.52, places=2)
        self.assertAlmostEqual(rows[1]["post_to_delivery_seconds"], 60.03, places=2)
        scenario.run_now[0]["post_epoch"] = T0 - 100.0
        verdicts = scenario.verdicts()
        self.assertIs(verdicts["run_now_latency_within_120s"]["pass"], False)
        self.assertIs(verdicts["run_now_latency_within_120s"]["gating"], False)
        self.assertEqual(check.exit_status_for(verdicts)[0], check.EXIT_OK)

    def test_where_each_request_fell_in_the_tick_cycle_is_recorded(self) -> None:
        item = Scenario().verdicts()["run_now_latency_within_120s"]
        briefing, recap = item["detail"]["jobs"]
        # Made before the scheduler started: it ran in the first tick, the best case.
        self.assertIs(briefing["posted_before_the_scheduler_started"], True)
        self.assertIsNone(briefing["seconds_after_a_tick"])
        self.assertAlmostEqual(briefing["tick_wait_seconds"], 43.0, places=3)
        # Made 0.5 s after the tick of poll 3 (and of the scheduled briefing): it waited
        # almost a whole interval for the tick of poll 4.
        self.assertIs(recap["posted_before_the_scheduler_started"], False)
        self.assertAlmostEqual(recap["seconds_after_a_tick"], 0.5, places=3)
        self.assertAlmostEqual(recap["tick_wait_seconds"], 59.51, places=3)
        self.assertEqual(item["detail"]["scheduler_started_utc"], check.utc(T0 + 47.9))
        self.assertIn("worst case", item["rule"])
        # Without the log line of the scheduler start, that part is unknown, not false.
        evidence = Scenario().evidence()
        evidence.scheduler_started_epoch = None
        rows = check.verdict_latency(evidence)["detail"]["jobs"]
        self.assertIsNone(rows[0]["posted_before_the_scheduler_started"])

    def test_a_new_event_record_must_be_named_in_the_message_of_its_run(self) -> None:
        scenario = Scenario()
        item = scenario.verdicts()["delivered_text_equals_ledger_text"]
        named = [row for row in item["detail"]["records"] if row["kind"] == "new_event"]
        self.assertEqual(len(named), 3)
        self.assertTrue(all(row["ok"] for row in named))
        self.assertEqual({row["rule"] for row in named}, {"title named in the delivered message"})
        scenario.responses["e-w2"] = "Watcher\nNew event detected: something else"
        item = scenario.verdicts()["delivered_text_equals_ledger_text"]
        self.assertIs(item["pass"], False)
        bad = [row["execution_id"] for row in item["detail"]["records"] if not row["ok"]]
        self.assertEqual(bad, ["e-w2"])
        scenario = Scenario()
        for row in scenario.deliveries:
            if row["kind"] == "new_event":
                row.pop("title")
        self.assertIs(scenario.verdicts()["delivered_text_equals_ledger_text"]["pass"], False)

    def test_a_new_event_line_and_a_counted_item_are_checked_as_the_plugin_records_them(
        self,
    ) -> None:
        # The plugin now keeps the line of a new event, and flags an item that the message
        # only counted (``shown`` false) instead of showing it.
        scenario = Scenario()
        for row in scenario.deliveries:
            if row["kind"] == "new_event":
                row["text"] = row["title"]
        item = scenario.verdicts()["delivered_text_equals_ledger_text"]
        named = [row for row in item["detail"]["records"] if row["kind"] == "new_event"]
        self.assertEqual({row["rule"] for row in named}, {"contained in the delivered message"})
        self.assertIs(item["pass"], True)
        counted = next(row for row in scenario.deliveries if row["kind"] == "alert")
        counted["shown"] = False
        counted["text"] = "an alert line the message left out"
        self.assertIs(scenario.verdicts()["delivered_text_equals_ledger_text"]["pass"], False)
        run = str(counted["execution_id"])
        scenario.responses[run] += "\n(1 alert not shown here; ask me: what alerts ...)"
        item = scenario.verdicts()["delivered_text_equals_ledger_text"]
        self.assertIs(item["pass"], True)
        self.assertIn(
            "counted in the delivered message", {row["rule"] for row in item["detail"]["records"]}
        )

    def test_the_scheduled_briefing_must_run_at_its_slot_and_deliver(self) -> None:
        scenario = Scenario()
        scenario.slot = T0 + 240.0
        self.assertIs(scenario.verdicts()["scheduled_briefing_fired"]["pass"], False)
        scenario = Scenario()
        scenario.executions = [r for r in scenario.executions if r["id"] != "e-sched-b"]
        self.assertIsNone(scenario.verdicts()["scheduled_briefing_fired"]["pass"])

    def test_a_counted_send_fails_and_no_count_is_not_shown(self) -> None:
        scenario = Scenario()
        scenario.broker = {"fake_google": {"send_requests": 1}}
        self.assertIs(scenario.verdicts()["zero_mail_sends"]["pass"], False)
        scenario.broker = {}
        self.assertIsNone(scenario.verdicts()["zero_mail_sends"]["pass"])

    def test_the_lead_window_event_is_reported_informationally(self) -> None:
        scenario = Scenario()
        item = scenario.verdicts()["lead_window_meeting_alert"]
        self.assertIs(item["pass"], True)
        self.assertIs(item["gating"], False)
        scenario.alerts[3][1] = ("alert", "catch_up", "m6-lead-1|x", "Catch-up")
        for row in scenario.deliveries:
            if row.get("alert_kind") == "meeting":
                row["alert_kind"] = "catch_up"
        self.assertIs(scenario.verdicts()["lead_window_meeting_alert"]["pass"], False)

    def test_weather_and_news_lines_are_read_from_the_briefings(self) -> None:
        scenario = Scenario()
        item = scenario.verdicts()["weather_and_news_not_available"]
        self.assertIs(item["pass"], True)
        self.assertIs(item["gating"], False)
        scenario.responses["e-now-b"] = "Briefing\n- Weather: 18 C, light rain\n- News: none"
        scenario.deliveries[0]["text"] = scenario.responses["e-now-b"]
        self.assertIs(scenario.verdicts()["weather_and_news_not_available"]["pass"], False)

    def test_an_empty_run_shows_nothing_and_exits_with_5(self) -> None:
        verdicts = check.compute_verdicts(check.Evidence())
        gating = [item["pass"] for item in verdicts.values() if item["gating"]]
        self.assertTrue(all(value is None for value in gating))
        self.assertEqual(check.exit_status_for(verdicts)[0], check.EXIT_NOT_SHOWN)

    def test_a_verdict_that_raises_is_recorded_as_not_shown(self) -> None:
        evidence = check.Evidence(runs=[{"status": "completed", "plugin_line": 7}])
        verdicts = check.compute_verdicts(evidence)
        self.assertIsNone(verdicts["every_run_has_source_cron_and_matching_trigger"]["pass"])
        self.assertIn(
            "not computed", verdicts["every_run_has_source_cron_and_matching_trigger"]["rule"]
        )

    def test_exit_status(self) -> None:
        ok = {"pass": True, "gating": True}
        off = {"pass": False, "gating": True}
        unknown = {"pass": None, "gating": True}
        info = {"pass": False, "gating": False}
        self.assertEqual(check.exit_status_for({"a": ok, "b": info}), (check.EXIT_OK, []))
        self.assertEqual(check.exit_status_for({"a": ok, "b": unknown})[0], check.EXIT_NOT_SHOWN)
        code, reasons = check.exit_status_for({"a": off, "b": unknown})
        self.assertEqual(code, check.EXIT_VERDICT_FALSE)
        self.assertEqual(reasons, ["false: a", "not shown: b"])


class RunTableTests(unittest.TestCase):
    def test_runs_are_joined_with_their_output_line_records_and_model_counts(self) -> None:
        evidence = Scenario().evidence()
        runs = {run["execution_id"]: run for run in evidence.runs}
        self.assertEqual(len(runs), 7)
        self.assertEqual(runs["e-now-b"]["trigger_expected"], "run_now")
        self.assertEqual(runs["e-sched-b"]["trigger_expected"], "schedule")
        self.assertEqual(runs["e-w1"]["output_file"], "e-w1.md")
        self.assertTrue(runs["e-w1"]["delivered"])
        self.assertFalse(runs["e-w4"]["delivered"])
        self.assertTrue(runs["e-w4"]["response_silent"])
        self.assertTrue(runs["e-w4"]["hermes_logged_silent_skip"])
        self.assertEqual(runs["e-w1"]["plugin_line"]["function_named"], FUNCTION)
        self.assertEqual(runs["e-now-b"]["activity_record"]["operator_path"], "api_jobs_run")
        self.assertEqual(len(runs["e-w1"]["ledger_records"]), 3)
        self.assertNotIn("text", runs["e-w1"]["ledger_records"][0])
        self.assertAlmostEqual(runs["e-w1"]["duration_seconds"], 1.0, places=3)

    def test_a_run_claimed_after_the_end_of_the_check_is_left_out(self) -> None:
        scenario = Scenario()
        evidence = check.build_runs(
            scenario.executions,
            JOBS,
            plugin_lines=[],
            outputs={},
            deliveries=None,
            skip_lines=[],
            model_records=[],
            ledger={},
            until=T0 + 200.0,
        )
        self.assertEqual(
            sorted(run["execution_id"] for run in evidence), ["e-now-b", "e-w1", "e-w2"]
        )

    def test_a_row_of_another_job_or_a_missed_row_is_no_run(self) -> None:
        rows = [
            _execution("e-other", "ddddddddddd4", T0, slot=T0),
            _execution("e-miss", WATCHER_ID, T0, slot=T0, status="missed"),
        ]
        runs = check.build_runs(
            rows,
            JOBS,
            plugin_lines=[],
            outputs={},
            deliveries=None,
            skip_lines=[],
            model_records=[],
            ledger={},
        )
        self.assertEqual(runs, [])

    def test_a_queued_delivery_is_shown_by_its_status(self) -> None:
        scenario = Scenario()
        runs = check.build_runs(
            scenario.executions[:1],
            JOBS,
            plugin_lines=[],
            outputs=scenario.outputs(),
            deliveries=[{"execution_id": "e-now-b", "status": "delivered", "content": ""}],
            skip_lines=[],
            model_records=[],
            ledger={},
        )
        self.assertEqual(runs[0]["deliveries_db_row"], "delivered")

    def test_polls_carry_slot_minute_offset_and_expected_items(self) -> None:
        polls = Scenario().evidence().polls
        self.assertEqual(len(polls), 4)
        self.assertEqual(
            [poll["slot_minute"] for poll in polls], ["01:01", "01:02", "01:03", "01:04"]
        )
        self.assertEqual([poll["start_offset_seconds"] for poll in polls], [48.02] * 4)
        self.assertEqual([poll["slots_skipped_before"] for poll in polls], [None, 0, 0, 0])
        self.assertEqual(
            [[item["item_id"] for item in poll["expected_items"]] for poll in polls],
            [["m6-today-1", "m6-new-1", "m6-urgent-1"], ["m6-lead-1"], ["m6-urgent-2"], []],
        )
        self.assertTrue(all(item["found"] for poll in polls for item in poll["expected_items"]))


class ParserTests(unittest.TestCase):
    REGISTER_OUTPUT = "\n".join(
        [
            '{"ts":"2026-11-15T00:52:47.493Z","component":"a3-state","kind":"registration",'
            '"event":"delivery_target","mode":"home_channel"}',
            '{"ts":"2026-11-15T00:52:47.622Z","component":"a3-state","kind":"registration",'
            '"action":"created","event":"job","fields":[],"job":"a3-briefing","job_id":"abfaf3ba4ae2"}',
            '{"ts":"2026-11-15T00:52:47.624Z","component":"a3-state","kind":"registration",'
            '"action":"created","event":"job","fields":[],"job":"a3-recap","job_id":"a788f4709f3f"}',
            '{"ts":"2026-11-15T00:52:47.626Z","component":"a3-state","kind":"registration",'
            '"action":"created","event":"job","fields":[],"job":"a3-watcher","job_id":"c887140437a2"}',
            '{"ts":"2026-11-15T00:52:47.626Z","component":"a3-state","kind":"registration",'
            '"created":3,"errors":0,"event":"summary","outcome":"ok","paused":0,"removed":0,'
            '"unchanged":0,"updated":0}',
            "A3_RUN_NOW_JOBS=a3-briefing=abfaf3ba4ae2,a3-recap=a788f4709f3f",
        ]
    )

    def test_register_output(self) -> None:
        report = check.parse_register_output(self.REGISTER_OUTPUT)
        self.assertEqual(report["delivery_target"], "home_channel")
        self.assertEqual(
            report["jobs"]["a3-watcher"], {"action": "created", "job_id": "c887140437a2"}
        )
        self.assertEqual(report["summary"]["created"], 3)
        self.assertEqual(
            report["run_now_jobs"], {"a3-briefing": "abfaf3ba4ae2", "a3-recap": "a788f4709f3f"}
        )
        self.assertEqual(report["errors"], [])

    def test_register_output_of_a_failed_registration(self) -> None:
        text = (
            '{"component":"a3-state","kind":"registration","action":"error","error_type":'
            '"RegistrationUnavailable","event":"job","job":"*","job_id":"","stage":"list"}\n'
            "A3_RUN_NOW_JOBS=\n"
        )
        report = check.parse_register_output(text)
        self.assertEqual(report["run_now_line"], "A3_RUN_NOW_JOBS=")
        self.assertEqual(report["run_now_jobs"], {})
        self.assertEqual(report["errors"][0]["error_type"], "RegistrationUnavailable")
        self.assertEqual(report["jobs"], {})

    def test_run_now_line(self) -> None:
        line = "A3_RUN_NOW_JOBS=a3-briefing=abfaf3ba4ae2, a3-recap=XYZ,broken,a3-x=0123456789ab"
        self.assertEqual(
            check.parse_run_now_line(line),
            {"a3-briefing": "abfaf3ba4ae2", "a3-x": "0123456789ab"},
        )
        self.assertEqual(check.parse_run_now_line("nothing"), {})

    def test_registration_report_of_two_runs(self) -> None:
        first = check.parse_register_output(self.REGISTER_OUTPUT)
        second_text = self.REGISTER_OUTPUT.replace('"action":"created"', '"action":"unchanged"')
        second_text = second_text.replace('"created":3', '"created":0').replace(
            '"unchanged":0', '"unchanged":3'
        )
        second = check.parse_register_output(second_text)
        jobs = [
            check.job_view({"id": "abfaf3ba4ae2", "name": "a3-briefing", "prompt": "p"}),
            check.job_view({"id": "a788f4709f3f", "name": "a3-recap", "prompt": "p"}),
            check.job_view({"id": "c887140437a2", "name": "a3-watcher", "prompt": "p"}),
        ]
        report = check.registration_report(first, second, jobs, list(jobs))
        self.assertTrue(report["idempotent"], report["checks"])
        changed = [dict(job) for job in jobs]
        changed[2]["next_run_at"] = "2026-11-14T17:05:00-08:00"
        report = check.registration_report(first, second, jobs, changed)
        self.assertFalse(report["checks"]["store_unchanged_by_the_second"])
        self.assertFalse(report["idempotent"])
        report = check.registration_report(first, first, jobs, jobs)
        self.assertFalse(report["checks"]["second_changed_nothing"])

    def test_switch_report(self) -> None:
        slot = datetime(2026, 11, 14, 17, 3, tzinfo=ZONE)

        def jobs(deliver: str, watcher: str, briefing: str) -> list[dict[str, Any]]:
            return [
                {
                    "id": BRIEFING_ID,
                    "name": "a3-briefing",
                    "schedule": briefing,
                    "deliver": deliver,
                },
                {"id": RECAP_ID, "name": "a3-recap", "schedule": "0 18 * * *", "deliver": deliver},
                {"id": WATCHER_ID, "name": "a3-watcher", "schedule": watcher, "deliver": deliver},
            ]

        deployed = jobs("telegram", "*/5 * * * *", "3 17 * * *")
        switched = jobs("local", "* * * * *", "3 17 * * *")
        report = check.switch_report(deployed, switched, slot)
        self.assertTrue(report["ok"], report["checks"])
        self.assertEqual(report["deployed"]["a3-watcher"]["schedule"], "*/5 * * * *")
        self.assertEqual(report["for_this_run"]["a3-watcher"]["deliver"], "local")
        self.assertFalse(check.switch_report(deployed, deployed, slot)["ok"])
        self.assertFalse(check.switch_report(deployed, None, slot)["ok"])

    def test_job_view_keeps_fields_and_a_digest_of_the_prompt(self) -> None:
        record: dict[str, Any] = {
            "id": "abfaf3ba4ae2",
            "name": "a3-briefing",
            "prompt": "Morning briefing. Long fixed text.",
            "schedule": {"kind": "cron", "expr": "30 17 * * *", "display": "30 17 * * *"},
            "timezone": "America/Los_Angeles",
            "deliver": "telegram",
            "catch_up": True,
            "grace_minutes": 120,
            "next_run_at": "2026-11-14T17:30:00-08:00",
            "origin": {"chat": "x"},
        }
        view = check.job_view(record)
        self.assertEqual(view["schedule"], "30 17 * * *")
        self.assertEqual(view["prompt_chars"], len(record["prompt"]))
        self.assertEqual(len(view["prompt_sha256"]), 16)
        self.assertNotIn("prompt", view)
        self.assertNotIn("origin", view)
        self.assertEqual(check.job_view({"schedule": "* * * * *"})["schedule"], "* * * * *")

    def test_output_document_with_frames(self) -> None:
        prompt = "Check things.\n## Response\nnot the answer\n**Response Characters:** 3"
        answer = "Line one\n## Response\nline three"
        document = (
            "# Cron Job: a3-watcher\n\n**Job ID:** ccccccccccc3\n"
            "**Run Time:** 2026-11-14 17:00:48\n"
            f"**Schedule:** * * * * *\n\n**Prompt Characters:** {len(prompt)}\n## Prompt\n\n"
            f"{prompt}\n\n**Response Characters:** {len(answer)}\n## Response\n\n{answer}\n"
        )
        self.assertEqual(check.response_of_output(document), answer)
        legacy = "# Cron Job: x\n\n## Prompt\n\nask\n\n## Response\n\n  The answer.  \n"
        self.assertEqual(check.response_of_output(legacy), "The answer.")
        self.assertIsNone(check.response_of_output("# Cron Job: x\n\nError: broken\n"))
        truncated = document[:-10]
        self.assertNotEqual(check.response_of_output(truncated), answer)

    def test_silence_rule(self) -> None:
        self.assertTrue(check.is_silent("[SILENT] Nothing new to report since the last check."))
        self.assertTrue(check.is_silent("  [silent] nothing"))
        self.assertTrue(check.is_silent("NO_REPLY"))
        self.assertTrue(check.is_silent("Report line\n\nSILENT"))
        self.assertTrue(check.is_silent("SILENT.\nmore"))
        self.assertFalse(check.is_silent("We quoted [SILENT] in the middle of a line."))
        self.assertFalse(check.is_silent("Silent retry succeeded"))
        self.assertFalse(check.is_silent(""))
        self.assertFalse(check.is_silent(None))

    def test_hermes_silence_lines_are_read_once_with_their_time(self) -> None:
        dash = chr(0x2014)
        line = (
            "2026-11-14 16:56:56,821 INFO cron.scheduler: Job 'ccccccccccc3': agent returned "
            f"[SILENT] {dash} skipping delivery"
        )
        other = "2026-11-14 16:56:56,795 INFO cron.scheduler: Job 'a3-watcher' completed"
        found = check.hermes_skip_lines([f"{other}\n{line}\n", f"{line}\n"], ZONE)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["job_id"], "ccccccccccc3")
        expected = datetime(2026, 11, 14, 16, 56, 56, 821000, tzinfo=ZONE).timestamp()
        self.assertAlmostEqual(found[0]["wall"], expected, places=3)

    def test_the_scheduler_start_is_read_from_the_gateway_log(self) -> None:
        text = "\n".join(
            [
                "2026-11-14 18:09:52,159 INFO aiohttp.access: 127.0.0.1 GET /health 200",
                "2026-11-14 18:09:53,243 INFO gateway.run: Cron scheduler will tick 1 profile(s)",
                "2026-11-14 18:09:53,245 INFO cron.scheduler_provider: In-process cron "
                "scheduler started (interval=60s)",
                "2026-11-14 18:09:53,257 INFO cron.scheduler_provider: Multiplex cron "
                "scheduler started for 1 profile(s): ['default']",
            ]
        )
        expected = datetime(2026, 11, 14, 18, 9, 53, 245000, tzinfo=ZONE).timestamp()
        started = check.scheduler_started([text], ZONE)
        assert started is not None
        self.assertAlmostEqual(started, expected, places=3)
        self.assertIsNone(check.scheduler_started(["no such line"], ZONE))

    def test_delivery_outcomes_are_counted_per_record(self) -> None:
        records = [
            {"kind": "delivery", "outcome": "suppressed"},
            {"kind": "delivery", "outcome": "suppressed"},
            {"kind": "delivery", "outcome": "delivered"},
            {"kind": "briefing", "outcome": "delivered"},
        ]
        self.assertEqual(check.delivery_outcomes(records), {"delivered": 1, "suppressed": 2})
        self.assertEqual(check.delivery_outcomes([]), {})

    def test_component_lines(self) -> None:
        text = "\n".join(
            [
                'noise {"component":"a3-proactive","kind":"job_run","job":"a3-recap"}',
                '{"component":"a3-proactive","kind":"job_run","job":"a3-recap"}',
                '{"component":"a3-guard","event":"x"}',
                "{not json",
                '2026-11-14 INFO plugin: {"component": "a3-proactive", "kind": "other"}',
            ]
        )
        lines = check.parse_component_lines(text, "a3-proactive")
        self.assertEqual(len(lines), 2)
        self.assertEqual({line["kind"] for line in lines}, {"job_run", "other"})

    def test_plugin_line_view_keeps_known_fields_only(self) -> None:
        line = _plugin_line("e1", "a3-recap", "run_now", "delivered", text="secret body")
        view = check.plugin_line_view(line)
        self.assertNotIn("text", view)
        self.assertEqual(view["function_named"], FUNCTION)
        self.assertEqual(check.function_of({"handler": " h "}), "h")
        self.assertEqual(check.function_of({"function": ""}), "")


class SyntheticDataTests(unittest.TestCase):
    NOW = datetime(2026, 11, 14, 17, 0, tzinfo=ZONE)

    def test_base_items_are_synthetic_and_ascii(self) -> None:
        items = check.base_items(self.NOW)
        self.assertEqual(
            [item.item_id for item in items],
            ["m6-today-1", "m6-new-1", "m6-urgent-1", "m6-plain-1"],
        )
        data = check.google_data(1, items)
        text = json.dumps(data)
        self.assertTrue(text.isascii())
        for item in items:
            if item.kind == "mail":
                domain = item.sender.rsplit("@", 1)[1].rstrip(">")
                self.assertIn(domain, ("example.com", "example.org", "example.net"))
        self.assertEqual(len(data["events"]), 2)
        self.assertEqual(len(data["mails"]), 2)

    def test_urgent_items_are_urgent_to_the_plugin_and_the_plain_one_is_not(self) -> None:
        from a3_assistant import email_tools

        items = {item.item_id: item for item in check.base_items(self.NOW)}
        urgent = check.second_urgent_mail(self.NOW)
        for item in (items["m6-urgent-1"], urgent):
            self.assertTrue(email_tools.is_urgent(item.title, item.snippet), item.item_id)
            self.assertEqual(item.expect, "urgent_mail")
        plain = items["m6-plain-1"]
        self.assertFalse(email_tools.is_urgent(plain.title, plain.snippet))
        self.assertIsNone(plain.poll)

    def test_the_event_of_today_is_today_and_reported_only_when_it_is_ahead(self) -> None:
        for hour in (0, 9, 17, 21, 23):
            now = datetime(2026, 11, 14, hour, 30, tzinfo=ZONE)
            item = check.base_items(now)[0]
            assert item.start is not None
            self.assertEqual(item.start.date(), now.date(), hour)
            self.assertEqual(item.poll == 1, item.start > now, hour)
        tomorrow = check.base_items(self.NOW)[1]
        assert tomorrow.start is not None
        self.assertEqual(tomorrow.start.date(), (self.NOW + timedelta(days=1)).date())
        self.assertEqual(tomorrow.start.hour, 10)

    def test_the_lead_event_enters_its_window_between_the_second_and_the_third_poll(self) -> None:
        first = datetime(2026, 11, 15, 1, 1, 48, 250000, tzinfo=UTC)
        item = check.lead_event(first)
        assert item.start is not None
        opens = item.start - timedelta(minutes=check.LEAD_MINUTES)
        self.assertEqual(item.start.microsecond, 0)
        self.assertGreater(opens, first + timedelta(seconds=60))
        self.assertLessEqual(opens, first + timedelta(seconds=120))
        self.assertEqual((item.poll, item.expect), (2, "new_event"))

    def test_message_resource(self) -> None:
        item = check.base_items(self.NOW)[2]
        resource = check.gmail_resource(item)
        self.assertEqual(resource["labelIds"], ["INBOX", "UNREAD"])
        assert item.received is not None
        self.assertEqual(int(resource["internalDate"]), int(item.received.timestamp() * 1000))
        headers = {h["name"]: h["value"] for h in resource["payload"]["headers"]}
        self.assertEqual(headers["Subject"], item.title)
        self.assertEqual(headers["To"], "juniper.vale@example.com")
        self.assertEqual(headers["Date"], "Sat, 14 Nov 2026 16:40:00 -0800")
        data = resource["payload"]["body"]["data"]
        decoded = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8")
        self.assertEqual(decoded, item.snippet)

    def test_event_resource(self) -> None:
        item = check.base_items(self.NOW)[1]
        resource = check.calendar_resource(item)
        self.assertEqual(resource["start"]["dateTime"], "2026-11-15T10:00:00-08:00")
        self.assertEqual(resource["end"]["dateTime"], "2026-11-15T11:00:00-08:00")
        self.assertEqual(resource["status"], "confirmed")

    def test_mail_queries(self) -> None:
        unread = {"id": "a", "labelIds": ["INBOX", "UNREAD"]}
        starred = {"id": "b", "labelIds": ["INBOX", "STARRED"]}
        read = {"id": "c", "labelIds": ["INBOX"]}
        draft = {"id": "d", "labelIds": ["DRAFT"]}
        cases = {
            "is:unread in:inbox": ["a"],
            "in:inbox (is:unread OR is:starred)": ["a", "b"],
            "in:inbox newer_than:14d": ["a", "b", "c"],
            "in:drafts": ["d"],
        }
        for query, expected in cases.items():
            found = [
                m["id"] for m in (unread, starred, read, draft) if check.mail_matches(m, query)
            ]
            self.assertEqual(found, expected, query)

    def test_events_between(self) -> None:
        def event(name: str, start: str, end: str) -> dict[str, Any]:
            return {"id": name, "start": {"dateTime": start}, "end": {"dateTime": end}}

        events = [
            event("late", "2026-11-15T12:00:00Z", "2026-11-15T13:00:00Z"),
            event("early", "2026-11-14T09:00:00-08:00", "2026-11-14T10:00:00-08:00"),
            {"id": "all-day", "start": {"date": "2026-11-14"}, "end": {"date": "2026-11-15"}},
        ]
        found = check.events_between(
            events, "2026-11-14T00:00:00-08:00", "2026-11-15T00:00:00-08:00"
        )
        self.assertEqual([e["id"] for e in found], ["early"])
        self.assertEqual([e["id"] for e in check.events_between(events, "", "")], ["early", "late"])

    def test_data_file_is_replaced_whole(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "google-data.json"
            check.write_google_data(path, {"version": 1, "events": [], "mails": []})
            check.write_google_data(path, {"version": 2, "events": [], "mails": []})
            self.assertEqual(json.loads(path.read_text(encoding="ascii"))["version"], 2)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["google-data.json"])


class FakeGoogleAnswerTests(unittest.TestCase):
    def setUp(self) -> None:
        from a3_assistant.common import HttpResponse

        # By name: mypy knows this file as security.harness, and a second static name for
        # it would be an error.
        harness: Any = importlib.import_module("tests.security.harness")
        self.harness = harness
        self.response_type = HttpResponse
        self.google = harness.FakeGoogle()
        now = datetime(2026, 11, 14, 17, 0, tzinfo=ZONE)
        data = check.google_data(1, check.base_items(now))
        self.google.events = data["events"]
        self.google.mails = data["mails"]

    def ask(self, url: str) -> Any:
        return check.fake_google_answer(
            self.google, self.harness, self.response_type, "GET", url, {}, None, 5.0
        )

    def test_listings_follow_the_data_and_every_request_is_recorded(self) -> None:
        base = "https://example.test"
        drafts = self.ask(f"{base}{self.harness.MESSAGES_PATH}?q=in%3Adrafts")
        self.assertEqual(json.loads(drafts.body)["messages"], [])
        unread = self.ask(
            f"{base}{self.harness.MESSAGES_PATH}?q=is%3Aunread+in%3Ainbox&maxResults=1"
        )
        self.assertEqual(len(json.loads(unread.body)["messages"]), 1)
        calendar = (
            f"{base}{self.harness.CALENDAR_PREFIX}primary/events?timeMin=2026-11-15T00%3A00%3A00-08%3A00"
            "&timeMax=2026-11-16T00%3A00%3A00-08%3A00"
        )
        events = json.loads(self.ask(calendar).body)["items"]
        self.assertEqual([event["id"] for event in events], ["m6-new-1"])
        one = self.ask(f"{base}{self.harness.MESSAGES_PATH}/m6-urgent-1?format=metadata")
        self.assertEqual(json.loads(one.body)["id"], "m6-urgent-1")
        self.assertEqual(len(self.google.requests), 4)
        self.assertEqual(self.google.sends(), [])

    def test_request_kinds(self) -> None:
        h = self.harness
        self.assertEqual(check.request_kind(h.MESSAGES_PATH, "u", h), "mail_list")
        self.assertEqual(check.request_kind(h.MESSAGES_PATH + "/x", "u", h), "mail_get")
        self.assertEqual(check.request_kind(h.DRAFTS_PATH, "u", h), "draft")
        self.assertEqual(check.request_kind(h.CALENDAR_PREFIX + "p/events", "u", h), "calendar")
        self.assertEqual(check.request_kind("/oauth", h.TOKEN_URL, h), "token")
        self.assertEqual(check.request_kind("/elsewhere", "u", h), "other")


class DummyModelTests(unittest.TestCase):
    def test_answers_and_records_without_body_or_header(self) -> None:
        clock = iter([100.0, 101.0, 102.0, 103.0, 104.0, 105.0])
        model = check.DummyModel(clock=lambda: next(clock))
        marker = "private-prompt-" + "x" * 8
        body = json.dumps({"stream": True, "messages": [{"content": marker}]}).encode("utf-8")
        status, kind, parts = model.answer("POST", "/v1/chat/completions?api=1", body)
        self.assertEqual((status, kind), (200, "text/event-stream"))
        self.assertEqual(parts[-1], b"data: [DONE]\n\n")
        self.assertIn(check.DUMMY_REPLY.encode("utf-8"), b"".join(parts))
        status, kind, parts = model.answer("POST", "/v1/chat/completions", b"{}")
        self.assertEqual(kind, "application/json")
        reply = json.loads(b"".join(parts))
        self.assertEqual(reply["choices"][0]["message"]["content"], check.DUMMY_REPLY)
        status, kind, parts = model.answer("GET", "/api/v1/models", b"")
        self.assertEqual(json.loads(b"".join(parts))["data"][0]["id"], check.DUMMY_MODEL)
        records = model.records()
        self.assertEqual(
            records,
            [
                {"method": "POST", "path": "/v1/chat/completions", "wall": 100.0},
                {"method": "POST", "path": "/v1/chat/completions", "wall": 102.0},
                {"method": "GET", "path": "/api/v1/models", "wall": 104.0},
            ],
        )
        self.assertNotIn(marker, json.dumps(records))

    def test_the_server_on_loopback_counts_what_hermes_would_send(self) -> None:
        model = check.DummyModel()
        port = model.start()
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/chat/completions",
                data=json.dumps({"model": "m", "messages": []}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(request, timeout=10) as answer:
                data = json.loads(answer.read())
            self.assertEqual(data["choices"][0]["message"]["content"], check.DUMMY_REPLY)
            with opener.open(f"http://127.0.0.1:{port}/v1/models", timeout=10) as answer:
                self.assertEqual(json.loads(answer.read())["object"], "list")
        finally:
            model.stop()
        self.assertEqual([r["method"] for r in model.records()], ["POST", "GET"])

    def test_classes_windows_and_summary(self) -> None:
        self.assertEqual(check.classify_request("post"), "inference")
        self.assertEqual(check.classify_request("GET"), "metadata")
        records = [
            {"method": "POST", "path": "/v1/chat/completions", "wall": 10.0},
            {"method": "GET", "path": "/v1/models", "wall": 11.0},
            {"method": "POST", "path": "/v1/chat/completions", "wall": 50.0},
        ]
        self.assertEqual(check.requests_in(records, 9.0, 12.0), {"inference": 1, "metadata": 1})
        summary = check.model_summary(records, [(9.0, 12.0)])
        self.assertEqual(summary["requests_total"], 3)
        self.assertEqual(summary["inference_requests_total"], 2)
        self.assertEqual(summary["outside_every_run_window"], {"inference": 1, "metadata": 0})
        self.assertEqual(summary["by_method_and_path"]["POST /v1/chat/completions"], 2)

    def test_stream_flag_only(self) -> None:
        self.assertTrue(check.wants_stream(b'{"stream": true}'))
        self.assertFalse(check.wants_stream(b'{"stream": "yes"}'))
        self.assertFalse(check.wants_stream(b"not json"))
        self.assertEqual(check.request_path("/a?b=c"), "/a")


class ReaderTests(unittest.TestCase):
    def _executions_db(self, path: Path, rows: list[dict[str, Any]]) -> None:
        columns = list(_execution("x", WATCHER_ID, T0, slot=T0))
        with contextlib.closing(sqlite3.connect(path)) as database:
            database.execute(f"create table executions ({', '.join(columns)})")
            for row in rows:
                database.execute(
                    f"insert into executions values ({', '.join('?' for _ in columns)})",
                    [row[name] for name in columns],
                )
            database.commit()

    def test_rows_are_read_read_only_and_a_missing_database_is_not_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "executions.db"
            self.assertIsNone(check.read_rows(path, "executions"))
            self.assertFalse(path.exists())
            self._executions_db(path, [_execution("e1", WATCHER_ID, T0, slot=T0)])
            before = path.stat().st_mtime_ns
            rows = check.read_rows(path, "executions")
            assert rows is not None
            self.assertEqual(rows[0]["id"], "e1")
            self.assertEqual(rows[0]["scheduled_instant"], _instant(T0))
            self.assertEqual(path.stat().st_mtime_ns, before)
            self.assertIsNone(check.read_rows(path, "jobs"))
            self.assertIsNone(check.read_rows(path, "deliveries"))

    def test_outputs_and_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "output" / WATCHER_ID
            folder.mkdir(parents=True)
            answer = "[SILENT] Nothing new to report since the last check."
            document = (
                "# Cron Job: a3-watcher\n\n**Prompt Characters:** 3\n## Prompt\n\nask\n\n"
                f"**Response Characters:** {len(answer)}\n## Response\n\n{answer}\n"
            )
            (folder / "2026-11-14_17-01-49.md").write_text(document, encoding="utf-8")
            outputs = check.read_outputs(Path(tmp) / "output", [WATCHER_ID, BRIEFING_ID])
            self.assertEqual(outputs[BRIEFING_ID], [])
            self.assertEqual(outputs[WATCHER_ID][0]["response"], answer)
            ledger = Path(tmp) / "ledger"
            ledger.mkdir()
            (ledger / "deliveries-2026-11-14.jsonl").write_text(
                '{"kind":"briefing","text":"a"}\n{torn\n[1,2]\n{"kind":"recap"}\n',
                encoding="utf-8",
            )
            (ledger / "activity-2026-11-15.jsonl").write_text(
                '{"kind":"job_run"}\n', encoding="utf-8"
            )
            (ledger / "notes.jsonl").write_text('{"kind":"x"}\n', encoding="utf-8")
            streams = check.read_ledger(ledger)
            self.assertEqual([r["kind"] for r in streams["deliveries"]], ["briefing", "recap"])
            self.assertEqual(len(streams["activity"]), 1)
            self.assertEqual(
                check.read_ledger(Path(tmp) / "absent"), {"activity": [], "deliveries": []}
            )


class MonitorTests(unittest.TestCase):
    def test_data_changes_follow_the_finished_polls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "executions.db"
            written: list[Mapping[str, Any]] = []
            now = [T0]
            monitor = check.Monitor(
                executions_db=database,
                data_file=Path(tmp) / "google-data.json",
                items=[],
                zone=ZONE,
                clock=lambda: now[0],
                writer=lambda path, data: written.append(data),
            )
            monitor.job_ids = {
                "a3-briefing": BRIEFING_ID,
                "a3-recap": RECAP_ID,
                "a3-watcher": WATCHER_ID,
            }
            monitor.write(1, check.base_items(datetime.fromtimestamp(T0, ZONE)), {})
            monitor.poll()  # no database yet: nothing happens
            self.assertEqual(monitor.version, 1)
            rows = [_execution("w1", WATCHER_ID, T0 + 108.0, slot=T0 + 60.0)]
            ReaderTests()._executions_db(database, rows)
            now[0] = T0 + 112.0
            monitor.poll()
            self.assertEqual(monitor.version, 2)
            change = monitor.changes[-1]
            self.assertEqual(change["added"], ["m6-lead-1"])
            opens = check.epoch(change["lead_window_opens_utc"])
            self.assertAlmostEqual(opens, T0 + 108.02 + check.LEAD_ENTRY_SECONDS, delta=1.0)
            monitor.poll()
            self.assertEqual(monitor.version, 2)
            database.unlink()
            rows.append(_execution("w2", WATCHER_ID, T0 + 168.0, slot=T0 + 120.0))
            ReaderTests()._executions_db(database, rows)
            now[0] = T0 + 172.0
            monitor.poll()
            self.assertEqual(monitor.version, 3)
            self.assertEqual(monitor.changes[-1]["added"], ["m6-urgent-2"])
            self.assertEqual([data["version"] for data in written], [1, 2, 3])
            self.assertEqual(len(written[-1]["mails"]), 3)
            self.assertEqual(len(written[-1]["events"]), 3)

    def test_done_waits_for_every_run_or_its_bound(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "executions.db"
            now = [T0 + 30.0]
            monitor = check.Monitor(
                executions_db=database,
                data_file=Path(tmp) / "data.json",
                items=[],
                zone=ZONE,
                clock=lambda: now[0],
                writer=lambda path, data: None,
            )
            monitor.job_ids = {
                "a3-briefing": BRIEFING_ID,
                "a3-recap": RECAP_ID,
                "a3-watcher": WATCHER_ID,
            }
            monitor.version = 3
            monitor.gateway_ready = T0
            monitor.briefing_slot = T0 + 180.0
            monitor.posts = {"a3-briefing": T0 + 5.0, "a3-recap": T0 + 5.0}
            self.assertFalse(monitor.step())
            rows = [
                _execution("b", BRIEFING_ID, T0 + 48.0, slot=None),
                _execution("r", RECAP_ID, T0 + 48.0, slot=None),
                _execution("s", BRIEFING_ID, T0 + 228.0, slot=T0 + 180.0),
            ] + [
                _execution(f"w{i}", WATCHER_ID, T0 + 48.0 + 60 * i, slot=T0 + 60.0 * i)
                for i in range(1, 5)
            ]
            ReaderTests()._executions_db(database, rows)
            now[0] = T0 + 300.0
            self.assertTrue(monitor.step())
            self.assertFalse(monitor.in_flight())
            # Without any run, the bounds end the wait.
            database.unlink()
            ReaderTests()._executions_db(database, [])
            monitor.rows = []
            now[0] = T0 + 120.0
            self.assertFalse(monitor.step())
            now[0] = T0 + 10_000.0
            self.assertTrue(monitor.step())

    def _late_monitor(self, database: Path, now: list[float]) -> Any:
        monitor = check.Monitor(
            executions_db=database,
            data_file=database.with_name("data.json"),
            items=[],
            zone=ZONE,
            clock=lambda: now[0],
            writer=lambda path, data: None,
        )
        monitor.job_ids = {
            "a3-briefing": BRIEFING_ID,
            "a3-recap": RECAP_ID,
            "a3-watcher": WATCHER_ID,
        }
        monitor.version = 3
        monitor.gateway_ready = T0
        monitor.posts = {"a3-briefing": T0 + 5.0}
        monitor.late_job = check.LATE_RUN_NOW_JOB
        monitor.late_after = check.LATE_RUN_NOW_AFTER_POLL
        return monitor

    def test_the_late_request_falls_due_once_its_poll_was_claimed(self) -> None:
        self.assertEqual((check.LATE_RUN_NOW_JOB, check.LATE_RUN_NOW_AFTER_POLL), ("a3-recap", 3))
        self.assertEqual(check.EARLY_RUN_NOW_JOBS, ("a3-briefing",))
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "executions.db"
            now = [T0 + 200.0]
            monitor = self._late_monitor(database, now)
            monitor.briefing_slot = T0 + 180.0
            rows = [
                _execution(f"w{i}", WATCHER_ID, T0 + 48.0 + 60 * i, slot=T0 + 60.0 * i)
                for i in (1, 2)
            ]
            ReaderTests()._executions_db(database, rows)
            self.assertFalse(monitor.step_until_late_request())
            self.assertFalse(monitor.late_request_due())
            # Poll 3 is claimed and still running: the first wait ends, the request is due.
            database.unlink()
            rows.append(_execution("w3", WATCHER_ID, T0 + 228.0, slot=T0 + 180.0, status="running"))
            ReaderTests()._executions_db(database, rows)
            now[0] = T0 + 228.4
            self.assertTrue(monitor.step_until_late_request())
            self.assertTrue(monitor.late_request_due())
            self.assertFalse(monitor.done())
            # Once the caller has made it, it is not due again.
            monitor.posts["a3-recap"] = T0 + 228.41
            self.assertFalse(monitor.late_request_due())

    def test_the_first_wait_also_ends_when_the_watcher_stops_before_that_poll(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "executions.db"
            now = [T0 + 120.0]
            monitor = self._late_monitor(database, now)
            rows = [
                _execution("b", BRIEFING_ID, T0 + 48.0, slot=None),
                _execution("w1", WATCHER_ID, T0 + 108.0, slot=T0 + 60.0),
            ]
            ReaderTests()._executions_db(database, rows)
            self.assertFalse(monitor.step_until_late_request())
            now[0] = T0 + 109.02 + check.NEXT_POLL_LIMIT_SECONDS + 1.0
            self.assertTrue(monitor.step_until_late_request())
            self.assertFalse(monitor.late_request_due())

    def test_done_waits_for_a_late_request_until_the_wait_for_the_watcher_is_over(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "executions.db"
            now = [T0 + 120.0]
            monitor = self._late_monitor(database, now)
            rows = [
                _execution("b", BRIEFING_ID, T0 + 48.0, slot=None),
                _execution("w1", WATCHER_ID, T0 + 108.0, slot=T0 + 60.0),
            ]
            ReaderTests()._executions_db(database, rows)
            monitor.poll()
            # The request has not been made: it is owed, not done...
            self.assertFalse(monitor._run_now_done("a3-recap", now[0]))
            # ...until the watcher's bound has passed.
            now[0] = T0 + 109.02 + check.NEXT_POLL_LIMIT_SECONDS + 1.0
            self.assertTrue(monitor._run_now_done("a3-recap", now[0]))
            # Without a late job (the operator never listened) nothing is owed.
            monitor.late_job = None
            now[0] = T0 + 120.0
            self.assertTrue(monitor._run_now_done("a3-recap", now[0]))

    def test_the_monitor_makes_no_request(self) -> None:
        # It is driven by the waiting loop of the check; the requests are made by the caller
        # between two waits, so that no waiting loop starts a run (tests/test_no_sleep_polling).
        source = inspect.getsource(check.Monitor)
        for name in ("post_run_now", "http_call", "poster"):
            self.assertNotIn(name, source)


class OptionAndPlaceTests(unittest.TestCase):
    def test_defaults(self) -> None:
        options = check.parse_args([])
        self.assertEqual(options.sandbox, "on")
        self.assertIsNone(options.timezone)
        self.assertEqual(options.max_minutes, 15.0)
        self.assertEqual(options.start_timeout, 120.0)
        self.assertEqual(options.hermes_root, check.DEFAULT_HERMES_ROOT)
        self.assertEqual(options.protect, ())

    def test_values_and_repeated_protect(self) -> None:
        options = check.parse_args(
            [
                "--workdir",
                "/tmp/w",
                "--out",
                "/tmp/r.json",
                "--timezone",
                "UTC",
                "--protect",
                "/srv/a",
                "--protect",
                "/srv/b",
                "--sandbox",
                "auto",
                "--max-minutes",
                "9",
            ]
        )
        self.assertEqual(options.protect, (Path("/srv/a"), Path("/srv/b")))
        self.assertEqual(
            (options.timezone, options.sandbox, options.max_minutes), ("UTC", "auto", 9.0)
        )

    def test_bad_values_are_usage_errors(self) -> None:
        for arguments in (
            ["--start-timeout", "0"],
            ["--max-minutes", "5"],
            ["--max-minutes", "500"],
            ["--timezone", "Nowhere/Land"],
            ["--sandbox", "maybe"],
        ):
            with self.subTest(arguments=arguments), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    check.parse_args(arguments)
                self.assertEqual(caught.exception.code, 2)

    def test_timezone_choice(self) -> None:
        self.assertEqual(check.resolve_timezone("UTC", {"timezone": "Europe/Paris"}), "UTC")
        self.assertEqual(check.resolve_timezone(None, {"timezone": "Europe/Paris"}), "Europe/Paris")
        self.assertEqual(
            check.resolve_timezone(None, {"timezone": "Bad/Zone"}), check.DEFAULT_TIMEZONE
        )
        self.assertEqual(check.resolve_timezone(None, {}), check.DEFAULT_TIMEZONE)

    def test_protected_places_hold_the_owner_homes(self) -> None:
        options = check.parse_args(
            ["--hermes-root", "/srv/art/hermes-v0.22.7", "--protect", "/srv/x"]
        )
        places = {str(path) for path in check.protected_places(options, {"HERMES_HOME": "/data/h"})}
        self.assertIn(str(Path.home() / ".hermes"), places)
        self.assertIn("/data/h", places)
        self.assertIn("/srv/x", places)
        self.assertIn("/srv/art/hermes-home", places)
        self.assertIn("/srv/art/hermes-home-owner", places)

    def test_run_directory_is_new_and_never_in_the_repository_or_a_protected_place(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            options = check.parse_args(["--workdir", str(base)])
            first = check.choose_run_dir(options, [], [ROOT], stamp="20261114T010000Z")
            second = check.choose_run_dir(options, [], [ROOT], stamp="20261114T010000Z")
            self.assertNotEqual(first, second)
            self.assertTrue(first.name.startswith("a3-m6-cron-20261114T010000Z-"))
            self.assertEqual(list(first.iterdir()), [])
            owner = base / "owner-home"
            inside = check.parse_args(["--workdir", str(owner / "w")])
            with self.assertRaises(check.PreflightError):
                check.choose_run_dir(inside, [owner], [ROOT])
            self.assertFalse(owner.exists())
        in_repo = check.parse_args(["--workdir", str(ROOT / "planning")])
        with self.assertRaises(check.PreflightError):
            check.choose_run_dir(in_repo, [], [ROOT])

    def test_an_out_file_in_the_repository_is_refused_by_the_gate_check(self) -> None:
        options = check.parse_args(["--out", str(ROOT / "planning" / "evidence" / "x.json")])
        with self.assertRaises(check.PreflightError):
            check.gate.check_output_paths(options, [], check.gate.repository_tops())

    def test_main_stops_before_anything_when_hermes_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                status = check.main(
                    ["--hermes-root", str(Path(tmp) / "none"), "--workdir", str(work)]
                )
            self.assertEqual(status, check.EXIT_PREFLIGHT)
            self.assertIn("--hermes-root", errors.getvalue())
            self.assertFalse(work.exists())

    def test_main_refuses_an_out_file_in_the_repository_first(self) -> None:
        out = ROOT / "planning" / "evidence" / "m6-cron-check-should-not-exist.json"
        before = sys.dont_write_bytecode
        try:
            with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
                status = check.main(["--hermes-root", str(Path(tmp) / "none"), "--out", str(out)])
            self.assertEqual(status, check.EXIT_PREFLIGHT)
            self.assertFalse(out.exists())
            self.assertTrue(sys.dont_write_bytecode)
        finally:
            sys.dont_write_bytecode = before


class ConfigAndEnvironmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.hermes_config = check.gate.load_hermes_config(ROOT)
        self.baseline = self.hermes_config.security_baseline()

    def test_the_baseline_survives_and_only_the_model_keys_are_added(self) -> None:
        config = check.build_run_config(self.baseline, "http://127.0.0.1:18000/v1")
        self.assertTrue(check.gate.contains_baseline(config, self.baseline))
        self.assertEqual(set(config) - set(self.baseline), {"model"})
        self.assertEqual(
            config["model"],
            {
                "default": check.DUMMY_MODEL,
                "provider": "custom",
                "base_url": "http://127.0.0.1:18000/v1",
                "context_length": check.CONTEXT_LENGTH,
            },
        )
        self.assertTrue(self.hermes_config.render_yaml(config).isascii())
        facts = check.configuration_facts(config, self.baseline)
        self.assertTrue(facts["config_contains_baseline"])
        self.assertTrue(facts["model_base_url_is_loopback"])
        self.assertEqual(facts["added_top_level_keys"], ["model"])

    def test_configuration_facts_read_the_timezone_and_wrap_keys(self) -> None:
        baseline = {"timezone": "America/Los_Angeles", "cron": {"wrap_response": False}}
        facts = check.configuration_facts({**baseline, "model": {}}, baseline)
        self.assertEqual(facts["baseline_timezone_key"], "America/Los_Angeles")
        self.assertIs(facts["baseline_cron_wrap_response"], False)
        self.assertIsNone(check.configuration_facts({}, {})["baseline_cron_wrap_response"])

    def test_hermes_environment_is_built_from_nothing(self) -> None:
        fake = "-".join(["tok", "from", "caller", "0000"])
        caller = {
            "HOME": "/work/caller",
            "USER": "caller",
            "TMPDIR": "/tmp/t",
            "HERMES_HOME": "/work/caller/.hermes",
            "TELEGRAM_BOT_TOKEN": fake,
            "API_SERVER_KEY": fake,
            "A3_BROKER_KEY": fake,
            "PYTHONPATH": "/odd",
        }
        env = check.hermes_environment(
            Path("/run/home"), caller, zone="America/Los_Angeles", state_dir=Path("/run/state")
        )
        self.assertNotIn(fake, env.values())
        self.assertEqual(env["HERMES_HOME"], "/run/home")
        self.assertEqual(env["TZ"], "America/Los_Angeles")
        self.assertEqual(env["A3_TIMEZONE"], "America/Los_Angeles")
        self.assertEqual(env["A3_BRIEFING_NEWS"], "on")
        self.assertEqual(env["A3_STATE_RUNTIME_DIR"], "/run/state")
        self.assertEqual(env["PYTHONPATH"], str(ROOT / "src"))
        self.assertTrue(Path(env["DEADLINE_RADAR_SCRIPT"]).is_file())
        inherited = {name for name in env if caller.get(name) == env[name]}
        self.assertEqual(inherited, {"HOME", "USER", "TMPDIR"})

    def test_operator_environment_holds_its_own_names_only(self) -> None:
        base = {"PATH": "/usr/bin", "HERMES_HOME": "/run/home", "A3_BROKER_KEY": "b", "TZ": "UTC"}
        operator_key = "o" * 40
        api_key = "h" * 40
        env = check.operator_environment(
            base, port=9, api_port=10, api_key=api_key, operator_key=operator_key, run_now_value="v"
        )
        self.assertNotIn("HERMES_HOME", env)
        self.assertNotIn("A3_BROKER_KEY", env)
        self.assertEqual(env["A3_OPERATOR_KEY"], operator_key)
        self.assertEqual(env["API_SERVER_KEY"], api_key)
        self.assertEqual(env["A3_HERMES_API_BASE_URL"], "http://127.0.0.1:10")
        self.assertEqual(env["A3_RUN_NOW_JOBS"], "v")
        self.assertEqual(env["TZ"], "UTC")

    def test_briefing_slot_is_two_to_three_minutes_ahead(self) -> None:
        for now in (
            datetime(2026, 11, 14, 16, 52, 10, 500000, tzinfo=ZONE),
            datetime(2026, 11, 14, 16, 52, 0, tzinfo=ZONE),
            datetime(2026, 11, 14, 23, 58, 30, tzinfo=ZONE),
        ):
            slot = check.briefing_time_for(now)
            ahead = (slot - now).total_seconds()
            self.assertGreaterEqual(ahead, 120.0, now)
            self.assertLess(ahead, 180.0, now)
            self.assertEqual((slot.second, slot.microsecond), (0, 0))
        midnight = check.briefing_time_for(datetime(2026, 11, 14, 23, 58, 30, tzinfo=ZONE))
        self.assertEqual(check.cron_of(midnight), "1 0 * * *")
        self.assertEqual(check.cron_of(datetime(2026, 11, 14, 17, 3, tzinfo=ZONE)), "3 17 * * *")

    def test_job_names_and_schedules_are_those_of_the_registration(self) -> None:
        from a3_state import registration

        self.assertEqual(
            check.PROACTIVE_JOBS,
            (registration.BRIEFING_JOB, registration.RECAP_JOB, registration.WATCHER_JOB),
        )
        self.assertEqual(check.RUN_NOW_JOBS, registration.RUN_NOW_JOB_NAMES)
        self.assertEqual(check.DEPLOYED_WATCHER_SCHEDULE, registration.WATCHER_SCHEDULE)
        self.assertEqual(check.RUN_NOW_VARIABLE, registration.RUN_NOW_VARIABLE)

    def test_the_jobs_child_answers_in_json_and_never_raises(self) -> None:
        for arguments in (["bogus"], ["list"], ["set", "{not json"]):
            with self.subTest(arguments=arguments):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = check.jobs_child(arguments)
                answer = json.loads(out.getvalue().strip().splitlines()[-1])
                # No Hermes in the test interpreter: every command reports a failure by name.
                self.assertEqual(code, 1)
                self.assertIs(answer["ok"], False)
                self.assertTrue(answer["error_type"])


class ResultTests(unittest.TestCase):
    def _result(self) -> dict[str, Any]:
        options = check.parse_args([])
        result: dict[str, Any] = check.new_result(
            options,
            started=T0,
            zone="America/Los_Angeles",
            sandbox_state="on",
            fell_back=False,
            protected=4,
            errors=[],
        )
        return result

    def test_the_result_has_every_part_and_is_ascii_json(self) -> None:
        result = self._result()
        for key in (
            "schema",
            "check",
            "environment",
            "configuration",
            "upstreams",
            "registration",
            "run_settings",
            "gateway",
            "operator",
            "run_now",
            "runs",
            "watcher",
            "model",
            "ledger",
            "hermes_databases",
            "verdicts",
            "exit_status",
            "exit_reasons",
            "processes",
            "errors",
            "limits",
        ):
            self.assertIn(key, result)
        self.assertEqual(result["schema"], "a3-m6-cron-check/1")
        self.assertEqual(result["watcher"]["deployed_schedule"], "*/5 * * * *")
        self.assertEqual(result["watcher"]["run_schedule"], "* * * * *")
        self.assertTrue(json.dumps(result, ensure_ascii=True).isascii())
        self.assertTrue(any("M8" in line for line in result["limits"]))

    def test_conclude_takes_the_status_from_the_verdicts_of_a_complete_run_only(self) -> None:
        result = self._result()
        result["verdicts"] = Scenario().verdicts()
        result["completed"] = True
        self.assertEqual(check.conclude(result, check.EXIT_OK), check.EXIT_OK)
        self.assertEqual(result["exit_status"], check.EXIT_OK)
        result["completed"] = False
        self.assertEqual(check.conclude(result, check.EXIT_OK), check.EXIT_FAILED)
        self.assertEqual(check.conclude(result, 130), 130)

    def test_secrets_never_reach_the_written_result(self) -> None:
        secret = "".join(["9a", "8b", "7c", "6d"] * 8)
        result = self._result()
        result["errors"].append(f"key {secret} in a note")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "result.json"
            written, problem = check.gate.write_result_with_fallback(path, path, result, [secret])
            self.assertEqual((written, problem), (path, ""))
            text = path.read_text(encoding="ascii")
            self.assertNotIn(secret, text)
            self.assertEqual(json.loads(text)["schema"], "a3-m6-cron-check/1")

    def test_a_scenario_result_holds_no_absolute_home_path(self) -> None:
        result = self._result()
        result["verdicts"] = Scenario().verdicts()
        text = json.dumps(result)
        self.assertNotIn(str(Path.home()), text)
        self.assertNotIn(os.sep + "Users" + os.sep, text)


class SourceTests(unittest.TestCase):
    def test_the_script_and_its_sheet_are_ascii(self) -> None:
        self.assertTrue(SCRIPT.read_bytes().isascii())
        self.assertTrue(DOC.read_bytes().isascii())

    def test_the_sheet_lists_every_exit_status_of_the_script(self) -> None:
        text = DOC.read_text(encoding="ascii")
        for name in ("EXIT_OK", "EXIT_FAILED", "EXIT_USAGE", "EXIT_PREFLIGHT"):
            self.assertIn(f"| {getattr(check, name)} |", text, name)
        for name in ("EXIT_VERDICT_FALSE", "EXIT_NOT_SHOWN"):
            self.assertIn(f"| {getattr(check, name)} |", text, name)
        self.assertIn("| 130, 143, 129 |", text)
        for name, _ in check.VERDICTS:
            self.assertIn(f"`{name}`", text, name)


if __name__ == "__main__":
    unittest.main()
