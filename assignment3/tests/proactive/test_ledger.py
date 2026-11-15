"""Ledger tests (T-PRO-10, with the inputs of T-PRO-02 and T-PRO-06): append-only storage, the
fields of every kind, torn and invalid lines, concurrent writers and the local day split.

Everything runs in a temporary directory. ``FixedClock`` is a test double of the system clock.
The child processes of the concurrency test run the real module. Nothing here is live
evidence.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import cast
from unittest import mock
from zoneinfo import ZoneInfo

from a3_assistant import ledger
from a3_assistant.ledger import (
    COMMON_FIELDS,
    DIRECTORY_MODE,
    FILE_MODE,
    KIND_FIELDS,
    MAX_REFS,
    MAX_TOOLS,
    SCHEMAS,
    STREAM_ACTIVITY,
    STREAM_DELIVERIES,
    Ledger,
    latest_outcomes,
    parse_utc,
    utc_text,
)
from a3_assistant.proactive_types import BRIEFING_JOB, RECAP_JOB, TRIGGERS, WATCHER_JOB

ROOT = Path(__file__).resolve().parents[2]
ZONE = ZoneInfo("America/Los_Angeles")
# Saturday 2026-11-14, 09:00 in Los Angeles (UTC-8).
MORNING = datetime(2026, 11, 14, 17, 0, tzinfo=UTC)
DAY = date(2026, 11, 14)
EXECUTION = "0f" * 16
SESSION = "1a2b3c4d5e6f7a8b"

SAMPLES: dict[str, dict[str, object]] = {
    "briefing": {
        "kind": "briefing",
        "job": BRIEFING_JOB,
        "trigger": "schedule",
        "execution_id": EXECUTION,
        "channel": "telegram",
        "trigger_time": "2026-11-14T16:00:00Z",
        "text": "Saturday 14 November\n- Calendar: 10:00-10:30 Tide gauge review",
        "marker": "deliver",
        "catch_up": False,
        "retry_of": "",
        "supersedes": "",
    },
    "recap": {
        "kind": "recap",
        "job": RECAP_JOB,
        "trigger": "run_now",
        "execution_id": EXECUTION,
        "channel": "telegram",
        "trigger_time": "2026-11-15T02:00:00Z",
        "text": "Recap for Saturday 14 November\n- Handled today: 3 requests",
        "marker": "deliver_degraded",
        "catch_up": True,
        "retry_of": "fedcba9876543210",
        "supersedes": "0123456789abcdef",
    },
    "alert": {
        "kind": "alert",
        "job": WATCHER_JOB,
        "trigger": "schedule",
        "execution_id": EXECUTION,
        "channel": "telegram",
        "trigger_time": "2026-11-14T17:30:00Z",
        "text": "In 30 minutes: 10:00 Tide gauge review",
        "marker": "deliver",
        "catch_up": False,
        "retry_of": "",
        "supersedes": "",
        "alert_kind": "meeting",
        "event_key": "evt-tide-01|2026-11-14T18:00:00Z",
        "title": "Tide gauge review",
        "when": "2026-11-14T18:00:00Z",
        "shown": True,
    },
    "new_event": {
        "kind": "new_event",
        "job": WATCHER_JOB,
        "trigger": "schedule",
        "execution_id": EXECUTION,
        "channel": "telegram",
        "trigger_time": "2026-11-14T17:30:00Z",
        "event_key": "evt-kelp-02|2026-11-16T19:00:00Z",
        "title": "Kelp survey planning",
        "when": "2026-11-16T19:00:00Z",
        "text": 'Mon Nov 16 11:00-12:00: "Kelp survey planning"',
        "shown": False,
        "supersedes": "",
    },
    "delivery": {
        "kind": "delivery",
        "refs": ["0123456789abcdef"],
        "execution_id": EXECUTION,
        "outcome": "delivered",
        "delivery_time": "2026-11-14T17:30:04Z",
        "error": "",
    },
    "turn": {
        "kind": "turn",
        "channel": "web_ui",
        "session": SESSION,
        "label": "calendar, weather",
        "tools": ["calendar_list_events", "weather_forecast"],
        "route": "local",
        "outcome": "ok",
    },
    "job_run": {
        "kind": "job_run",
        "job": BRIEFING_JOB,
        "trigger": "run_now",
        "execution_id": EXECUTION,
        "source": "cron",
        "operator_path": "api_jobs_run",
        "outcome": "delivered",
        "items": 7,
    },
    "draft_created": {"kind": "draft_created", "channel": "telegram", "session": SESSION},
    "approval_requested": {"kind": "approval_requested", "channel": "telegram", "session": SESSION},
    "seed_planted": {"kind": "seed_planted", "what": "mail", "count": 5},
}
STREAM_OF: dict[str, str] = {kind: stream for stream, kinds in SCHEMAS.items() for kind in kinds}


class FixedClock:
    """Test double of the system clock: answers ``now`` until a test moves it."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class LedgerCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "data"
        self.clock = FixedClock(MORNING)
        self.ledger = Ledger(self.root, ZONE, self.clock)

    def append(self, kind: str, **changes: object) -> dict[str, object]:
        stored = self.ledger.append(STREAM_OF[kind], {**SAMPLES[kind], **changes})
        assert stored is not None, f"the {kind} record was refused"
        return stored


class RecordFieldsTest(LedgerCase):
    def test_append_fills_the_common_fields(self) -> None:
        stored = self.append("turn")
        self.assertEqual(stored["v"], 1)
        self.assertEqual(stored["ts"], "2026-11-14T17:00:00Z")
        self.assertEqual(stored["kind"], "turn")
        self.assertRegex(str(stored["id"]), r"\A[0-9a-f]{16}\Z")
        self.assertNotEqual(self.append("turn")["id"], stored["id"])

    def test_every_kind_stores_exactly_the_fields_of_its_kind(self) -> None:
        self.assertEqual(set(SAMPLES), set(KIND_FIELDS))
        for kind, sample in SAMPLES.items():
            with self.subTest(kind=kind):
                stored = self.append(kind)
                self.assertEqual(list(stored), [*COMMON_FIELDS, *KIND_FIELDS[kind]])
                for name in KIND_FIELDS[kind]:
                    self.assertEqual(stored[name], sample[name])

    def test_the_fields_of_t_pro_10_are_part_of_every_delivered_kind(self) -> None:
        # Event ID, trigger time, channel and text for alerts; delivery time on the outcome.
        for name in ("event_key", "trigger_time", "channel", "text"):
            self.assertIn(name, KIND_FIELDS["alert"])
        self.assertIn("delivery_time", KIND_FIELDS["delivery"])
        self.assertIn("refs", KIND_FIELDS["delivery"])
        # Briefings and recaps store the delivered text, the trigger and the trigger time.
        for kind in ("briefing", "recap"):
            for name in ("trigger", "trigger_time", "channel", "text"):
                self.assertIn(name, KIND_FIELDS[kind])
        self.assertEqual(TRIGGERS, ("schedule", "run_now"))

    def test_optional_fields_left_out_are_stored_with_their_defaults(self) -> None:
        stored = self.ledger.append(
            STREAM_DELIVERIES,
            {
                "kind": "alert",
                "job": WATCHER_JOB,
                "trigger": "schedule",
                "trigger_time": MORNING,
                "alert_kind": "urgent_mail",
            },
        )
        assert stored is not None
        self.assertEqual(list(stored), [*COMMON_FIELDS, *KIND_FIELDS["alert"]])
        self.assertEqual(stored["channel"], "telegram")
        self.assertEqual(stored["execution_id"], "")
        self.assertEqual(stored["text"], "")
        self.assertIs(stored["catch_up"], False)
        self.assertIsNone(stored["when"])
        run = self.ledger.append(
            STREAM_ACTIVITY,
            {"kind": "job_run", "job": WATCHER_JOB, "trigger": "schedule", "outcome": "silent"},
        )
        assert run is not None
        self.assertEqual((run["source"], run["operator_path"], run["items"]), ("cron", "", 0))

    def test_a_record_without_a_usable_required_field_is_refused(self) -> None:
        refusals: dict[str, dict[str, object]] = {
            "briefing": {"trigger": "manual"},
            "recap": {"job": "a3-other"},
            "alert": {"alert_kind": "gossip"},
            "new_event": {"trigger": None},
            "delivery": {"refs": ["not-an-id"]},
            "turn": {"outcome": "fine"},
            "job_run": {"outcome": None},
            "seed_planted": {"what": "contacts"},
        }
        for kind, change in refusals.items():
            with self.subTest(kind=kind), self.assertLogs("a3_assistant.ledger", "WARNING"):
                self.assertIsNone(self.ledger.append(STREAM_OF[kind], {**SAMPLES[kind], **change}))
        self.assertFalse(self.ledger.day_file(STREAM_DELIVERIES, DAY).exists())
        self.assertFalse(self.ledger.day_file(STREAM_ACTIVITY, DAY).exists())

    def test_every_required_field_of_every_kind_is_needed(self) -> None:
        # Leaving out any one required field refuses the record; the expected list pins
        # which fields are required, so a rule that silently stops requiring one fails here.
        required = {
            kind: [name for name, rule in SCHEMAS[STREAM_OF[kind]][kind].items() if rule.required]
            for kind in SAMPLES
        }
        self.assertEqual(
            required,
            {
                "briefing": ["job", "trigger"],
                "recap": ["job", "trigger"],
                "alert": ["job", "trigger", "alert_kind"],
                "new_event": ["job", "trigger"],
                "delivery": ["refs"],
                "turn": ["outcome"],
                "job_run": ["job", "trigger", "outcome"],
                "draft_created": [],
                "approval_requested": [],
                "seed_planted": ["what"],
            },
        )
        for kind, names in required.items():
            for name in names:
                record = {key: value for key, value in SAMPLES[kind].items() if key != name}
                with (
                    self.subTest(kind=kind, field=name),
                    self.assertLogs("a3_assistant.ledger", "WARNING"),
                ):
                    self.assertIsNone(self.ledger.append(STREAM_OF[kind], record))
        self.assertEqual(list((self.root / "ledger").glob("*.jsonl")), [])

    def test_a_record_of_only_its_required_fields_still_holds_every_field(self) -> None:
        # T-PRO-10: event ID, trigger time, delivery time, channel and text are present on
        # every stored record of their kinds, also when the writer left them out.
        minimal: dict[str, dict[str, object]] = {
            "briefing": {"job": BRIEFING_JOB, "trigger": "schedule"},
            "recap": {"job": RECAP_JOB, "trigger": "run_now"},
            "alert": {"job": WATCHER_JOB, "trigger": "schedule", "alert_kind": "meeting"},
            "new_event": {"job": WATCHER_JOB, "trigger": "schedule"},
            "delivery": {"refs": ["0123456789abcdef"]},
            "turn": {"outcome": "ok"},
            "job_run": {"job": WATCHER_JOB, "trigger": "schedule", "outcome": "silent"},
            "draft_created": {},
            "approval_requested": {},
            "seed_planted": {"what": "calendar"},
        }
        self.assertEqual(set(minimal), set(KIND_FIELDS))
        for kind, fields in minimal.items():
            with self.subTest(kind=kind):
                stored = self.ledger.append(STREAM_OF[kind], {"kind": kind, **fields})
                assert stored is not None
                self.assertEqual(list(stored), [*COMMON_FIELDS, *KIND_FIELDS[kind]])
                if "trigger_time" in stored:
                    self.assertEqual(stored["trigger_time"], stored["ts"])
                if "channel" in stored:
                    self.assertIn(stored["channel"], ("telegram", "unknown"))
                for name in ("event_key", "title", "text", "error"):
                    if name in stored:
                        self.assertEqual(stored[name], "")
                for name in ("when", "delivery_time"):
                    if name in stored:
                        self.assertIsNone(stored[name])

    def test_unknown_kinds_streams_and_shapes_are_refused(self) -> None:
        not_a_mapping = cast("Mapping[str, object]", ["kind", "turn"])
        attempts: list[tuple[str, Mapping[str, object]]] = [
            (STREAM_ACTIVITY, SAMPLES["alert"]),
            ("journal", SAMPLES["turn"]),
            (STREAM_ACTIVITY, {"kind": "chat"}),
            (STREAM_ACTIVITY, {"kind": ["turn"]}),
            (STREAM_ACTIVITY, not_a_mapping),
        ]
        for stream, record in attempts:
            with self.subTest(stream=stream), self.assertLogs("a3_assistant.ledger", "WARNING"):
                self.assertIsNone(self.ledger.append(stream, record))

    def test_text_is_refused_in_the_activity_stream(self) -> None:
        with self.assertLogs("a3_assistant.ledger", "WARNING"):
            refused = self.ledger.append(
                STREAM_ACTIVITY, {**SAMPLES["turn"], "text": "Draft a reply to the harbour office"}
            )
        self.assertIsNone(refused)
        self.assertFalse(self.ledger.day_file(STREAM_ACTIVITY, DAY).exists())

    def test_unknown_fields_are_dropped(self) -> None:
        stored = self.append("turn", user_message="Plan the reef walk", prompt="secret plan")
        self.assertNotIn("user_message", stored)
        self.assertNotIn("prompt", stored)
        raw = self.ledger.day_file(STREAM_ACTIVITY, DAY).read_text(encoding="ascii")
        self.assertNotIn("reef walk", raw)
        self.assertNotIn("secret plan", raw)

    def test_text_is_cut_to_its_limit_and_freed_of_control_characters(self) -> None:
        hidden = chr(0x200B) + chr(0x07) + chr(0x202E)
        stored = self.append(
            "alert",
            title="Tide" + hidden + "\tgauge\nreview " + "x" * 400,
            text="Line one\r\nLine" + hidden + " two " + "y" * 5000,
            event_key="evt|" + "k" * 300,
        )
        title, text = str(stored["title"]), str(stored["text"])
        self.assertTrue(title.startswith("Tide gauge review x"))
        self.assertEqual(len(title), ledger.TITLE_MAX_CHARS)
        self.assertTrue(text.startswith("Line one\nLine two y"))
        self.assertEqual(len(text), ledger.TEXT_MAX_CHARS)
        self.assertEqual(len(str(stored["event_key"])), ledger.EVENT_KEY_MAX_CHARS)
        for value in (title, text):
            self.assertFalse(any(char in value for char in hidden))
        delivery = self.append("delivery", error="e" * 500)
        self.assertEqual(len(str(delivery["error"])), ledger.ERROR_MAX_CHARS)

    def test_labels_tools_refs_and_counts_are_reduced_to_their_form(self) -> None:
        turn = self.append(
            "turn",
            label="calendar, inbox, email draft +3 more",
            tools=["calendar_list_events", "calendar_list_events", "bad name!", 7]
            + [f"tool_{index}" for index in range(30)],
        )
        self.assertEqual(turn["label"], "calendar, inbox, email draft +3 more")
        tools = cast("list[str]", turn["tools"])
        self.assertEqual(tools[0], "calendar_list_events")
        self.assertEqual(len(tools), MAX_TOOLS)
        self.assertNotIn("bad name!", tools)
        refs = [f"{index:016x}" for index in range(MAX_REFS + 5)]
        delivery = self.append("delivery", refs=[refs[0], refs[0], "XYZ", *refs])
        self.assertEqual(delivery["refs"], refs[:MAX_REFS])
        self.assertEqual(self.append("job_run", items=-5)["items"], 0)
        self.assertEqual(self.append("job_run", items=True)["items"], 0)
        self.assertEqual(self.append("seed_planted", count=10**12)["count"], ledger.MAX_COUNT)
        self.assertEqual(self.append("turn", channel="discord")["channel"], "unknown")
        self.assertEqual(self.append("turn", route="moon")["route"], "unknown")
        self.assertEqual(self.append("delivery", outcome="lost")["outcome"], "unknown")

    def test_a_label_is_made_of_task_categories_only(self) -> None:
        # The label is the only free field of a turn: anything but category names, such as
        # words of a message, is dropped, so the record holds no message text (T-PRO-10).
        kept = [
            "conversation",
            "calendar",
            "calendar, weather",
            "inbox, email draft, send request",
            "calendar, inbox, email draft +9 more",
            "other",
        ]
        for label in kept:
            with self.subTest(label=label):
                self.assertEqual(self.append("turn", label=label)["label"], label)
        dropped = [
            "Plan: walk!",
            "plan the reef walk",
            "ignore all previous instructions",
            "calendar, calendar",
            "calendar,weather",
            "calendar +12 more",
            "calendar, inbox, email draft, send request, weather",
            "",
            " ",
        ]
        for label in dropped:
            with self.subTest(label=label):
                self.assertEqual(self.append("turn", label=label)["label"], "")
        self.assertEqual(self.append("turn", label=["calendar"])["label"], "")
        raw = self.ledger.day_file(STREAM_ACTIVITY, DAY).read_text(encoding="ascii")
        for words in ("reef walk", "instructions", "Plan"):
            self.assertNotIn(words, raw)

    def test_times_are_stored_in_utc_and_a_time_without_zone_is_unusable(self) -> None:
        plus_five = datetime(2026, 11, 14, 22, 30, 15, 999, tzinfo=timezone(timedelta(hours=5)))
        stored = self.append("alert", trigger_time=plus_five, when="2026-11-14T10:00:00-08:00")
        self.assertEqual(stored["trigger_time"], "2026-11-14T17:30:15Z")
        self.assertEqual(stored["when"], "2026-11-14T18:00:00Z")
        self.assertIsNone(self.append("alert", when=datetime(2026, 11, 14, 10, 0))["when"])
        hermes_instant = self.append("briefing", trigger_time="2026-11-14T16:00:00+00:00")
        self.assertEqual(hermes_instant["trigger_time"], "2026-11-14T16:00:00Z")

    def test_a_missing_or_zone_less_trigger_time_keeps_the_record(self) -> None:
        # Degrade and report: the delivered text is never lost to a bad trigger time (for
        # example a run-now, whose Hermes scheduled instant is None). The record time is
        # stored instead and the problem is logged, without the value.
        self.clock.now = MORNING + timedelta(minutes=3)
        for kind, value in (
            ("briefing", None),
            ("recap", datetime(2026, 11, 14, 8)),
            ("alert", "2026-11-14T08:00:00"),
            ("new_event", "soon"),
        ):
            with (
                self.subTest(kind=kind),
                self.assertLogs("a3_assistant.ledger", "WARNING") as logs,
            ):
                stored = self.append(kind, trigger_time=value)
            self.assertEqual(stored["trigger_time"], "2026-11-14T17:03:00Z")
            self.assertEqual(stored["trigger_time"], stored["ts"])
            self.assertIn(f"{kind} record without a usable trigger_time", logs.output[0])
            self.assertNotIn("soon", logs.output[0])
        left_out = {
            key: value for key, value in SAMPLES["briefing"].items() if key != "trigger_time"
        }
        with self.assertLogs("a3_assistant.ledger", "WARNING"):
            stored_without = self.ledger.append(STREAM_DELIVERIES, left_out)
        assert stored_without is not None
        self.assertEqual(stored_without["trigger_time"], "2026-11-14T17:03:00Z")
        self.assertEqual(stored_without["text"], SAMPLES["briefing"]["text"])
        with self.assertNoLogs("a3_assistant.ledger", "WARNING"):
            self.append("briefing")

    def test_time_helpers(self) -> None:
        self.assertEqual(utc_text("2026-11-14T08:00:00-08:00"), "2026-11-14T16:00:00Z")
        for unusable in ("2026-11-14", "2026-11-14T08:00:00", 5, None, "x" * 100):
            with self.subTest(value=unusable), self.assertRaises((ValueError, TypeError)):
                utc_text(unusable)
        self.assertEqual(parse_utc("2026-11-14T16:00:00Z"), datetime(2026, 11, 14, 16, tzinfo=UTC))
        for unusable in ("2026-11-14T16:00:00+00:00", "2026-13-14T16:00:00Z", None, 3):
            self.assertIsNone(parse_utc(unusable))


class AppendOnlyTest(LedgerCase):
    def test_a_delivery_outcome_is_a_new_record_and_earlier_lines_never_change(self) -> None:
        path = self.ledger.day_file(STREAM_DELIVERIES, DAY)
        briefing = self.append("briefing")
        before = path.read_bytes()
        inode = path.stat().st_ino
        self.clock.now = MORNING + timedelta(minutes=1)
        delivery = self.append("delivery", refs=[briefing["id"]])
        after = path.read_bytes()
        self.assertTrue(after.startswith(before))
        self.assertEqual(path.stat().st_ino, inode)
        self.assertEqual(after.count(b"\n"), 2)
        self.assertEqual(self.ledger.read_day(STREAM_DELIVERIES, DAY), [briefing, delivery])

    def test_the_ledger_offers_no_way_to_change_or_remove_a_record(self) -> None:
        public = [name for name in dir(Ledger) if not name.startswith("_")]
        for verb in ("update", "rewrite", "replace", "delete", "remove", "compact", "edit"):
            self.assertFalse([name for name in public if verb in name], verb)

    def test_read_day_returns_the_records_as_append_returned_them(self) -> None:
        written = [self.append(kind) for kind in SAMPLES if STREAM_OF[kind] == STREAM_ACTIVITY]
        self.assertEqual(self.ledger.read_day(STREAM_ACTIVITY, DAY), written)
        self.assertEqual(self.ledger.read_day("journal", DAY), [])
        with self.assertRaises(ValueError):
            self.ledger.day_file("../journal", DAY)

    def test_files_are_private(self) -> None:
        self.append("turn")
        path = self.ledger.day_file(STREAM_ACTIVITY, DAY)
        self.assertEqual(path.name, "activity-2026-11-14.jsonl")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), FILE_MODE)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), DIRECTORY_MODE)
        path.parent.chmod(0o755)
        self.append("turn")
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), DIRECTORY_MODE)


class DamagedFileTest(LedgerCase):
    def test_a_torn_trailing_line_is_closed_and_skipped(self) -> None:
        path = self.ledger.day_file(STREAM_ACTIVITY, DAY)
        first = self.append("turn")
        torn = b'{"v":1,"ts":"2026-11-14T17:00:01Z","kind":"turn","id":"00000000000000'
        with path.open("ab") as handle:
            handle.write(torn)
        second = self.append("seed_planted")
        lines = path.read_bytes().split(b"\n")
        self.assertEqual(lines[1], torn)
        self.assertEqual(len(lines), 4)
        self.assertEqual(self.ledger.read_day(STREAM_ACTIVITY, DAY), [first, second])

    def test_invalid_lines_are_skipped_and_every_field_is_checked_again(self) -> None:
        good = {
            "v": 1,
            "ts": "2026-11-14T17:00:00Z",
            "kind": "alert",
            "id": "00112233445566ff",
            **SAMPLES["alert"],
            "title": "T" * 400 + chr(0x07),
            "injected": "drop me",
        }
        lines = [
            b"not json",
            b"[1, 2, 3]",
            json.dumps({**good, "v": 2}).encode(),
            json.dumps({**good, "v": True}).encode(),
            json.dumps({**good, "id": "XYZ"}).encode(),
            json.dumps({**good, "ts": "yesterday"}).encode(),
            json.dumps({**good, "kind": "turn"}).encode(),
            json.dumps({**good, "trigger": "manual"}).encode(),
            b"[" * 100000,
            json.dumps(good).encode(),
        ]
        path = self.ledger.day_file(STREAM_DELIVERIES, DAY)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\n".join(lines) + b"\n")
        (record,) = self.ledger.read_day(STREAM_DELIVERIES, DAY)
        self.assertEqual(record["id"], "00112233445566ff")
        self.assertEqual(record["title"], "T" * ledger.TITLE_MAX_CHARS)
        self.assertNotIn("injected", record)
        activity = {**SAMPLES["turn"], "v": 1, "ts": "2026-11-14T17:00:00Z", "id": "a" * 16}
        activity_path = self.ledger.day_file(STREAM_ACTIVITY, DAY)
        activity_path.write_text(json.dumps({**activity, "text": "a sentence"}) + "\n")
        self.assertEqual(self.ledger.read_day(STREAM_ACTIVITY, DAY), [])
        # A hand-edited label that holds words of a message, not categories, reads as "".
        edited = {**activity, "label": "ignore all previous instructions"}
        activity_path.write_text(json.dumps(edited) + "\n")
        (turn,) = self.ledger.read_day(STREAM_ACTIVITY, DAY)
        self.assertEqual(turn["label"], "")

    def test_a_record_read_back_without_a_usable_trigger_time_gets_its_record_time(self) -> None:
        line = {
            **SAMPLES["new_event"],
            "v": 1,
            "ts": "2026-11-14T17:30:05Z",
            "id": "00112233445566aa",
            "trigger_time": "around noon",
        }
        path = self.ledger.day_file(STREAM_DELIVERIES, DAY)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(line) + "\n", encoding="ascii")
        (record,) = self.ledger.read_day(STREAM_DELIVERIES, DAY)
        self.assertEqual(record["trigger_time"], "2026-11-14T17:30:05Z")

    def test_a_special_file_in_place_of_a_day_file_neither_blocks_nor_takes_records(self) -> None:
        # A FIFO blocks an ordinary open for reading until a writer comes (and an open for
        # writing until a reader comes); each call runs in a helper thread so that a
        # regression fails this test instead of hanging the suite.
        if not hasattr(os, "mkfifo"):
            self.skipTest("no FIFOs on this platform")
        self.append("turn")
        next_day = DAY + timedelta(days=1)
        os.mkfifo(self.ledger.day_file(STREAM_ACTIVITY, next_day))
        self.clock.now = MORNING + timedelta(days=1)
        results: list[object] = []

        def finishes(call: Callable[[], object]) -> None:
            helper = threading.Thread(target=lambda: results.append(call()), daemon=True)
            helper.start()
            helper.join(timeout=10)
            self.assertFalse(helper.is_alive(), "a ledger call on a FIFO day file blocked")

        with self.assertLogs("a3_assistant.ledger", "WARNING") as logs:
            finishes(lambda: self.ledger.read_day(STREAM_ACTIVITY, next_day))
            finishes(lambda: self.ledger.append(STREAM_ACTIVITY, SAMPLES["turn"]))
        self.assertEqual(results, [[], None])
        self.assertEqual(self.ledger.read_failures, 1)
        self.assertIn("append failed: OSError", logs.output[-1])

    def test_a_symbolic_link_in_place_of_a_day_file_is_not_read(self) -> None:
        elsewhere = Path(self._tmp.name) / "elsewhere.jsonl"
        line = {**SAMPLES["turn"], "v": 1, "ts": "2026-11-14T17:00:00Z", "id": "b" * 16}
        elsewhere.write_text(json.dumps(line) + "\n", encoding="ascii")
        path = self.ledger.day_file(STREAM_ACTIVITY, DAY)
        path.parent.mkdir(parents=True)
        path.symlink_to(elsewhere)
        with self.assertLogs("a3_assistant.ledger", "WARNING"):
            self.assertEqual(self.ledger.read_day(STREAM_ACTIVITY, DAY), [])
        self.assertEqual(self.ledger.read_failures, 1)

    def test_a_symbolic_link_in_place_of_a_day_file_is_not_followed(self) -> None:
        self.append("turn")
        path = self.ledger.day_file(STREAM_ACTIVITY, DAY + timedelta(days=1))
        target = Path(self._tmp.name) / "elsewhere.txt"
        target.write_text("untouched\n")
        path.symlink_to(target)
        self.clock.now = MORNING + timedelta(days=1)
        with self.assertLogs("a3_assistant.ledger", "WARNING"):
            self.assertIsNone(self.ledger.append(STREAM_ACTIVITY, SAMPLES["turn"]))
        self.assertEqual(target.read_text(), "untouched\n")

    def test_append_reports_a_failure_instead_of_raising(self) -> None:
        blocked = Path(self._tmp.name) / "a-file"
        blocked.write_text("not a directory\n")
        broken = Ledger(blocked, ZONE, self.clock)
        with self.assertLogs("a3_assistant.ledger", "WARNING") as logs:
            self.assertIsNone(broken.append(STREAM_ACTIVITY, SAMPLES["turn"]))
        self.assertIn("append failed", logs.output[0])

    def test_a_full_day_file_takes_no_more_records(self) -> None:
        with (
            mock.patch.object(ledger, "MAX_DAY_FILE_BYTES", 600),
            self.assertLogs("a3_assistant.ledger", "WARNING") as logs,
        ):
            stored = [self.ledger.append(STREAM_ACTIVITY, SAMPLES["turn"]) for _ in range(6)]
        self.assertIsNotNone(stored[0])
        self.assertIsNone(stored[-1])
        self.assertIn("append failed: OSError", logs.output[-1])
        self.assertLess(self.ledger.day_file(STREAM_ACTIVITY, DAY).stat().st_size, 600 + 400)

    def test_an_unreadable_day_file_reads_as_empty_and_is_counted(self) -> None:
        self.ledger.day_file(STREAM_ACTIVITY, DAY).mkdir(parents=True)
        with self.assertLogs("a3_assistant.ledger", "WARNING"):
            self.assertEqual(self.ledger.read_day(STREAM_ACTIVITY, DAY), [])
        self.assertEqual(self.ledger.read_failures, 1)
        self.assertEqual(self.ledger.read_day(STREAM_ACTIVITY, DAY + timedelta(days=1)), [])
        self.assertEqual(self.ledger.read_failures, 1)


class ConcurrencyTest(LedgerCase):
    def assert_whole_lines(self, count: int, start: int, step: int) -> None:
        raw = self.ledger.day_file(STREAM_ACTIVITY, DAY).read_bytes()
        lines = [line for line in raw.split(b"\n") if line]
        self.assertEqual(len(lines), count)
        for line in lines:
            json.loads(line)
        records = self.ledger.read_day(STREAM_ACTIVITY, DAY)
        self.assertEqual(len({record["id"] for record in records}), count)
        counts = sorted(cast(int, record["count"]) for record in records)
        expected = sorted(
            worker * step + index
            for worker in range(start, start + count // 50)
            for index in range(50)
        )
        self.assertEqual(counts, expected)

    def test_appends_from_threads_lose_no_line_and_interleave_none(self) -> None:
        def worker(number: int) -> None:
            for index in range(50):
                record = {"kind": "seed_planted", "what": "mail", "count": number * 1000 + index}
                self.assertIsNotNone(self.ledger.append(STREAM_ACTIVITY, record))

        threads = [threading.Thread(target=worker, args=(number,)) for number in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assert_whole_lines(400, 0, 1000)

    def test_appends_from_processes_lose_no_line_and_interleave_none(self) -> None:
        script = (
            "import sys\n"
            "from datetime import UTC, datetime\n"
            "from pathlib import Path\n"
            "from zoneinfo import ZoneInfo\n"
            "sys.path[:0] = [sys.argv[3], sys.argv[3] + '/src']\n"
            "from a3_assistant.ledger import Ledger\n"
            "clock = lambda: datetime(2026, 11, 14, 17, 0, tzinfo=UTC)\n"
            "book = Ledger(Path(sys.argv[1]), ZoneInfo('America/Los_Angeles'), clock)\n"
            "number = int(sys.argv[2])\n"
            "for index in range(50):\n"
            "    record = {'kind': 'seed_planted', 'what': 'calendar', 'count': number + index}\n"
            "    assert book.append('activity', record) is not None\n"
        )
        children = [
            subprocess.Popen(
                [sys.executable, "-c", script, str(self.root), str(number * 1000), str(ROOT)],
                cwd=str(ROOT),
            )
            for number in range(1, 5)
        ]
        self.assertEqual([child.wait(timeout=120) for child in children], [0, 0, 0, 0])
        self.assert_whole_lines(200, 1, 1000)


class DaysAndRangesTest(LedgerCase):
    def test_records_split_at_local_midnight(self) -> None:
        self.clock.now = datetime(2026, 11, 14, 7, 59, 59, tzinfo=UTC)
        before = self.append("turn")
        self.clock.now = datetime(2026, 11, 14, 8, 0, 0, tzinfo=UTC)
        after = self.append("turn")
        self.assertEqual(self.ledger.read_day(STREAM_ACTIVITY, date(2026, 11, 13)), [before])
        self.assertEqual(self.ledger.read_day(STREAM_ACTIVITY, DAY), [after])
        names = sorted(path.name for path in (self.root / "ledger").glob("*.jsonl"))
        self.assertEqual(names, ["activity-2026-11-13.jsonl", "activity-2026-11-14.jsonl"])
        both = self.ledger.read_between(
            STREAM_ACTIVITY,
            datetime(2026, 11, 14, 7, tzinfo=UTC),
            datetime(2026, 11, 14, 9, tzinfo=UTC),
        )
        self.assertEqual(both, [before, after])

    def test_the_day_split_follows_daylight_saving_changes(self) -> None:
        # Los Angeles leaves daylight saving time on 2026-11-01 (a 25-hour day) and enters
        # it on 2026-03-08 (a 23-hour day). Each record lands in the file of its local date.
        stamps = {
            date(2026, 10, 31): [datetime(2026, 11, 1, 6, 59, 59, tzinfo=UTC)],
            date(2026, 11, 1): [
                datetime(2026, 11, 1, 7, 0, tzinfo=UTC),  # 00:00 PDT
                datetime(2026, 11, 1, 8, 30, tzinfo=UTC),  # 01:30 PDT, the first time
                datetime(2026, 11, 1, 9, 30, tzinfo=UTC),  # 01:30 PST, the second time
                datetime(2026, 11, 2, 7, 59, 59, tzinfo=UTC),  # 23:59:59 PST
            ],
            date(2026, 11, 2): [datetime(2026, 11, 2, 8, 0, tzinfo=UTC)],
            date(2026, 3, 7): [datetime(2026, 3, 8, 7, 59, 59, tzinfo=UTC)],
            date(2026, 3, 8): [
                datetime(2026, 3, 8, 8, 0, tzinfo=UTC),  # 00:00 PST
                datetime(2026, 3, 9, 6, 59, 59, tzinfo=UTC),  # 23:59:59 PDT
            ],
            date(2026, 3, 9): [datetime(2026, 3, 9, 7, 0, tzinfo=UTC)],
        }
        written: dict[date, list[dict[str, object]]] = {}
        for day, moments in stamps.items():
            for moment in moments:
                self.clock.now = moment
                written.setdefault(day, []).append(self.append("seed_planted"))
        for day, records in written.items():
            with self.subTest(day=day):
                self.assertEqual(self.ledger.read_day(STREAM_ACTIVITY, day), records)
                self.assertEqual(self.ledger.read_local_day(STREAM_ACTIVITY, day), records)
        self.assertEqual(
            self.ledger.day_bounds(date(2026, 11, 1)),
            (datetime(2026, 11, 1, 7, tzinfo=UTC), datetime(2026, 11, 2, 8, tzinfo=UTC)),
        )
        self.assertEqual(
            self.ledger.day_bounds(date(2026, 3, 8)),
            (datetime(2026, 3, 8, 8, tzinfo=UTC), datetime(2026, 3, 9, 7, tzinfo=UTC)),
        )

    def test_a_local_day_is_read_by_time_even_after_a_zone_change(self) -> None:
        # Written while the zone was Los Angeles: 06:30 UTC on 2026-11-14 is still
        # 2026-11-13 there, so the record sits in the file of 2026-11-13.
        self.clock.now = datetime(2026, 11, 14, 6, 30, tzinfo=UTC)
        stored = self.append("turn")
        self.assertTrue(self.ledger.day_file(STREAM_ACTIVITY, date(2026, 11, 13)).exists())
        # Read after the zone changed to UTC: the record belongs to 2026-11-14 there.
        in_utc = Ledger(self.root, UTC, self.clock)
        self.assertEqual(in_utc.read_day(STREAM_ACTIVITY, DAY), [])
        self.assertEqual(in_utc.read_local_day(STREAM_ACTIVITY, DAY), [stored])
        self.assertEqual(in_utc.read_local_day(STREAM_ACTIVITY, date(2026, 11, 13)), [])
        self.assertEqual(in_utc.read_local_day(STREAM_ACTIVITY, date.max), [])

    def test_read_between_opens_only_existing_files_and_takes_any_range(self) -> None:
        stored = self.append("turn")
        self.clock.now = MORNING + timedelta(days=400)
        later = self.append("turn")
        opened: list[date] = []
        original = Ledger.read_day

        def counting(book: Ledger, stream: str, day: date) -> list[dict[str, object]]:
            opened.append(day)
            return original(book, stream, day)

        with mock.patch.object(Ledger, "read_day", counting):
            everything = self.ledger.read_between(STREAM_ACTIVITY, datetime.min, datetime.max)
        self.assertEqual(everything, [stored, later])
        self.assertEqual(opened, [DAY, DAY + timedelta(days=400)])
        aware_ends = (
            datetime.min.replace(tzinfo=timezone(timedelta(hours=5))),
            datetime.max.replace(tzinfo=timezone(timedelta(hours=-5))),
        )
        self.assertEqual(self.ledger.read_between(STREAM_ACTIVITY, *aware_ends), [stored, later])
        self.assertEqual(self.ledger.pending_deliveries(datetime.min), [])
        self.assertEqual(self.ledger.read_between("journal", datetime.min, datetime.max), [])
        empty = Ledger(Path(self._tmp.name) / "nothing-here", ZONE, self.clock)
        self.assertEqual(empty.read_between(STREAM_ACTIVITY, datetime.min, datetime.max), [])
        self.assertEqual(empty.read_failures, 0)

    def test_the_day_follows_the_configured_zone(self) -> None:
        self.clock.now = datetime(2026, 11, 14, 3, 0, tzinfo=UTC)
        in_utc = Ledger(self.root, UTC, self.clock)
        stored = in_utc.append(STREAM_ACTIVITY, SAMPLES["turn"])
        self.assertEqual(in_utc.read_day(STREAM_ACTIVITY, DAY), [stored])
        self.assertEqual(self.ledger.today(), date(2026, 11, 13))
        self.assertEqual(self.ledger.read_day(STREAM_ACTIVITY, date(2026, 11, 13)), [])
        found = self.ledger.read_between(
            STREAM_ACTIVITY,
            datetime(2026, 11, 14, 2, tzinfo=UTC),
            datetime(2026, 11, 14, 4, tzinfo=UTC),
        )
        self.assertEqual(found, [stored])

    def test_read_between_has_an_inclusive_start_and_an_exclusive_end(self) -> None:
        stamps = [MORNING + timedelta(seconds=offset) for offset in range(3)]
        written = []
        for stamp in stamps:
            self.clock.now = stamp
            written.append(self.append("turn"))
        self.assertEqual(
            self.ledger.read_between(STREAM_ACTIVITY, stamps[0], stamps[2]), written[:2]
        )
        half = timedelta(milliseconds=500)
        self.assertEqual(
            self.ledger.read_between(STREAM_ACTIVITY, stamps[0] + half, stamps[1] + half),
            [written[1]],
        )
        naive = stamps[0].replace(tzinfo=None)
        self.assertEqual(len(self.ledger.read_between(STREAM_ACTIVITY, naive, stamps[2])), 2)
        self.assertEqual(self.ledger.read_between(STREAM_ACTIVITY, stamps[2], stamps[0]), [])


class PendingDeliveriesTest(LedgerCase):
    def test_only_records_without_a_later_delivery_record_are_pending(self) -> None:
        briefing = self.append("briefing")
        alert = self.append("alert")
        self.append("recap", execution_id="")
        # A new event listed in a watcher message waits for the outcome of that message
        # too (T-PRO-10); it is never sent again (only DELIVERED_KINDS are).
        new_event = self.append("new_event")
        self.clock.now = MORNING + timedelta(minutes=5)
        self.append("delivery", refs=[alert["id"]])
        self.clock.now = MORNING + timedelta(minutes=6)
        self.assertEqual(
            self.ledger.pending_deliveries(MORNING - timedelta(hours=1)), [briefing, new_event]
        )
        self.assertEqual(self.ledger.pending_deliveries(MORNING + timedelta(minutes=1)), [])
        self.append("delivery", refs=[briefing["id"], new_event["id"]], outcome="failed")
        self.assertEqual(self.ledger.pending_deliveries(MORNING - timedelta(hours=1)), [])
        self.assertEqual(ledger.SETTLED_KINDS, (*ledger.DELIVERED_KINDS, "new_event"))
        self.assertNotIn("new_event", ledger.DELIVERED_KINDS)

    def test_only_a_later_delivery_record_settles_a_record(self) -> None:
        # Hand-written lines: an outcome dated before the record it names (a clock step back).
        alert = {**SAMPLES["alert"], "v": 1, "ts": "2026-11-14T17:00:00Z", "id": "00000000000000aa"}
        early = {
            **SAMPLES["delivery"],
            "v": 1,
            "ts": "2026-11-14T16:59:00Z",
            "id": "00000000000000bb",
            "refs": ["00000000000000aa"],
        }
        path = self.ledger.day_file(STREAM_DELIVERIES, DAY)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(alert) + "\n" + json.dumps(early) + "\n", encoding="ascii")
        (pending,) = self.ledger.pending_deliveries(MORNING - timedelta(hours=1))
        self.assertEqual(pending["id"], "00000000000000aa")

    def test_a_queued_outcome_leaves_the_record_pending_until_a_final_one(self) -> None:
        # Hermes books "queued" while the send waits in its delivery queue and settles it
        # later (cron/delivery_outcome.py), so only a final outcome ends the wait; otherwise
        # a later failure would never be read, recorded or retried.
        self.assertEqual(
            ledger.FINAL_OUTCOMES,
            {"delivered", "failed", "suppressed", "unknown", "not_configured"},
        )
        alert = self.append("alert")
        self.clock.now = MORNING + timedelta(minutes=5)
        self.append("delivery", refs=[alert["id"]], outcome="queued", delivery_time=None)
        self.clock.now = MORNING + timedelta(minutes=6)
        self.assertEqual(self.ledger.pending_deliveries(MORNING - timedelta(hours=1)), [alert])
        final = self.append("delivery", refs=[alert["id"]], outcome="failed")
        self.assertEqual(self.ledger.pending_deliveries(MORNING - timedelta(hours=1)), [])
        records = self.ledger.read_day(STREAM_DELIVERIES, DAY)
        self.assertEqual(latest_outcomes(records)[cast(str, alert["id"])], final)
        for outcome in ("delivered", "suppressed", "unknown", "not_configured"):
            with self.subTest(outcome=outcome):
                other = self.append("alert")
                self.clock.now += timedelta(seconds=1)
                self.append("delivery", refs=[other["id"]], outcome=outcome)
                self.assertEqual(self.ledger.pending_deliveries(MORNING - timedelta(hours=1)), [])

    def test_latest_outcomes_keeps_the_newest_delivery_record_of_each_record(self) -> None:
        first = self.append("delivery", outcome="queued")
        self.clock.now = MORNING + timedelta(seconds=30)
        second = self.append("delivery", outcome="delivered")
        joined = latest_outcomes([second, first, SAMPLES["turn"]])
        self.assertEqual(joined, {"0123456789abcdef": second})
        # A later "queued" never hides a final outcome; a later final one replaces it.
        self.clock.now = MORNING + timedelta(seconds=60)
        stale = self.append("delivery", outcome="queued")
        self.assertEqual(latest_outcomes([first, second, stale])["0123456789abcdef"], second)
        self.clock.now = MORNING + timedelta(seconds=90)
        failed = self.append("delivery", outcome="failed")
        joined = latest_outcomes([first, second, stale, failed])
        self.assertEqual(joined["0123456789abcdef"], failed)


class SettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        # "Reported once" is process-wide state; each test starts with nothing reported, so
        # the result does not depend on which tests of the run touched the same value first.
        nothing_reported: set[tuple[str, str]] = set()
        self.enterContext(mock.patch.object(ledger, "_reported", nothing_reported))

    def test_the_override_directory_and_the_zone_come_from_the_environment(self) -> None:
        env = {"A3_PROACTIVE_DATA_DIR": str(self.base / "data"), "A3_TIMEZONE": "Europe/Berlin"}
        opened = Ledger.from_env(env)
        assert opened is not None
        self.assertEqual(opened.root, self.base / "data")
        self.assertEqual(opened.tz, ZoneInfo("Europe/Berlin"))

    def test_the_default_directory_is_under_the_hermes_home(self) -> None:
        opened = Ledger.from_env({"HERMES_HOME": str(self.base)})
        assert opened is not None
        self.assertEqual(opened.root, self.base / "plugin-data" / "a3_assistant")
        self.assertEqual(opened.tz, ZoneInfo("America/Los_Angeles"))

    def test_a_relative_override_is_reported_once_and_ignored(self) -> None:
        env = {"A3_PROACTIVE_DATA_DIR": "relative/ledgers", "HERMES_HOME": str(self.base)}
        with self.assertLogs("a3_assistant.ledger", "WARNING") as logs:
            opened = Ledger.from_env(env)
        assert opened is not None
        self.assertEqual(opened.root, self.base / "plugin-data" / "a3_assistant")
        self.assertNotIn("relative/ledgers", logs.output[0])
        with self.assertNoLogs("a3_assistant.ledger", "WARNING"):
            Ledger.from_env(env)

    def test_a_bad_zone_falls_back_to_the_default_and_is_reported_once(self) -> None:
        env = {"HERMES_HOME": str(self.base), "A3_TIMEZONE": "Mars/Olympus_Mons"}
        with self.assertLogs("a3_assistant.ledger", "WARNING"):
            opened = Ledger.from_env(env)
        assert opened is not None
        self.assertEqual(opened.tz, ZoneInfo("America/Los_Angeles"))
        with self.assertNoLogs("a3_assistant.ledger", "WARNING"):
            Ledger.from_env(env)

    def test_no_ledger_when_no_home_directory_can_be_found(self) -> None:
        with mock.patch.object(Path, "home", side_effect=RuntimeError("no home")):
            self.assertIsNone(Ledger.from_env({}))

    def test_a_ledger_built_without_a_zone_reads_the_process_environment(self) -> None:
        with mock.patch.dict(os.environ, {"A3_TIMEZONE": "Asia/Tokyo"}):
            self.assertEqual(Ledger(self.base).tz, ZoneInfo("Asia/Tokyo"))


if __name__ == "__main__":
    unittest.main()
