"""Integration tests of the proactive jobs (SPEC 5.3): the plugin hook, the one job function,
the exactly-once markers, the per-run evidence, the live sources and the wiring.

T-PRO-06 (a no-change poll makes no model call; every run has source "cron" and a trigger;
no chat turn is a proactive run), T-PRO-07 (scheduled and run-now runs call the same
function object), T-PRO-10 (the deliveries record holds the delivered text), and the
carried M5 rows 10, 15 and 99 (10 kill-and-restore trials with the real job function and
the M5 marker service: 0 duplicate deliveries and a logged catch-up for a kill between the
claim and the hand-off).

Every test is offline with fixed clocks. ``FakeSources``, ``FakeMarkers``, ``FakeContext``,
``FakeTurn``, ``MemoryBucket``, ``FakeGoogle`` and the fake HTTP transports are test
doubles; the marker service of the kill-and-restore trials is the real M5 code on a Unix
socket in a temporary directory, in front of the in-memory bucket double. Nothing here is
live evidence. People are the invented names of the synthetic profile; addresses use
reserved example domains.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
import unittest
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast
from unittest import mock
from zoneinfo import ZoneInfo

from a3_assistant import (
    briefing,
    calendar_intel,
    deadline_tools,
    google_client,
    ledger_tools,
    proactive,
    recap,
    search_tools,
    watcher,
    weather_tools,
)
from a3_assistant.activity import ActivityRecorder
from a3_assistant.calendar_tools import Event
from a3_assistant.common import HttpResponse, UpstreamError, urllib_transport
from a3_assistant.ledger import STREAM_ACTIVITY, STREAM_DELIVERIES, Ledger
from a3_assistant.proactive import (
    CATCH_UP_PREFIX,
    LiveSources,
    ProactiveDeps,
    SlotSpec,
    failure_text,
    make_pre_llm_call_hook,
    people_from_text,
    profile_people,
    run_job,
    slot_name,
    telegram_plain,
)
from a3_assistant.proactive_types import (
    BRIEFING_JOB,
    BRIEFING_MAX_CHARS,
    RECAP_JOB,
    RECAP_MAX_CHARS,
    SILENT_PREFIX,
    SILENT_REPLY,
    WATCHER_JOB,
    DayForecast,
    DeadlineItem,
    Forecast,
    JobOutcome,
    MailItem,
    NewsItem,
    SourceError,
    SourceFailure,
)
from a3_state.bucket import ObjectInfo, ObjectNotFound, PreconditionFailed
from a3_state.markers import MarkerStore, daily_slot, event_slot, marker_key
from a3_state.service import MarkerClient, MarkerService

ROOT = Path(__file__).resolve().parents[2]
ZONE = ZoneInfo("America/Los_Angeles")
# Monday 2026-11-16, 08:00 in Los Angeles (UTC-8): the scheduled briefing slot.
NOW = datetime(2026, 11, 16, 16, 0, tzinfo=UTC)
SCHEDULED = "2026-11-16T08:00:00-08:00"
EXECUTION_ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
PEOPLE = ("Osric Pell", "Tavi Brandt", "Wren Okafor")


def local(day: int, hour: int, minute: int = 0) -> datetime:
    """A time of November 2026 in Los Angeles, as a UTC instant."""
    return datetime(2026, 11, day, hour, minute, tzinfo=ZONE).astimezone(UTC)


def event(event_id: str, title: str, start: datetime, minutes: int = 30, **extra: Any) -> Event:
    return Event(event_id, title, start, start + timedelta(minutes=minutes), **extra)


def message(message_id: str, sender: str, subject: str, snippet: str, **extra: Any) -> MailItem:
    return MailItem(
        message_id,
        sender,
        subject,
        snippet,
        extra.pop("received", NOW - timedelta(hours=1)),
        **extra,
    )


FORECAST = Forecast(
    place="Los Angeles, California, United States",
    current_temperature=12.0,
    days=(
        DayForecast(date(2026, 11, 16), 19.0, 9.0, 10.0, "partly cloudy"),
        DayForecast(date(2026, 11, 17), 18.0, 10.0, 40.0, "slight rain"),
    ),
)
TODAY_EVENTS = [
    event("tide-1", "Tide gauge review", local(16, 10, 30)),
    event("lantern-2", "Project Lanternfish sync with Tavi Brandt", local(16, 14, 0), 60),
]
INBOX = [
    message(
        "m1", "Wren Okafor <wren@example.org>", "Field kit return", "Please bring the kit back."
    ),
    message(
        "m2",
        "Dean Office <office@example.net>",
        "Deadline today: forms",
        "Due by 5 pm.",
        urgent=True,
    ),
]


@dataclass(frozen=True)
class Execution:
    """Test double of the Hermes ``CronExecution`` (cron/execution_identity.py:18-26)."""

    job_name: str
    execution_id: str = EXECUTION_ID
    source: str = "builtin"
    scheduled_instant: str | None = SCHEDULED
    started_at: str | None = None
    profile: str = "default"


class FixedClock:
    """Test double of the wall clock."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class StepClock:
    """Test double of the monotonic clock: moves only when a test moves it."""

    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value


class FakeSources:
    """Test double of ``ProactiveSources``: fixed answers, a failure or a block per part,
    and a log of every read (shared with the marker and ledger doubles for the order)."""

    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.events_list: list[Event] = list(TODAY_EVENTS)
        self.mail_by_query: dict[str, list[MailItem]] = {proactive.BRIEFING_MAIL_QUERY: INBOX}
        self.forecast_value = FORECAST
        self.deadline_list: list[DeadlineItem] = []
        self.news_list: list[NewsItem] = []
        # The pending send approvals; None reads as no reader given (``LiveSources``).
        self.approvals: int | None = None
        self.failing: dict[str, str] = {}
        self.blocking: dict[str, threading.Event] = {}

    def _enter(self, part: str) -> None:
        self.log.append(f"read:{part}")
        gate = self.blocking.get(part)
        if gate is not None:
            gate.wait(10)
        if part in self.failing:
            raise SourceError(part, self.failing[part])

    def events(self, start: datetime, end: datetime) -> list[Event]:
        self._enter("calendar")
        return [item for item in self.events_list if item.end > start and item.start < end]

    def mail(self, query: str, limit: int) -> list[MailItem]:
        self._enter(f"mail:{query}")
        return list(self.mail_by_query.get(query, []))[:limit]

    def forecast(self, location: str, days: int) -> Forecast:
        self._enter("weather")
        return self.forecast_value

    def deadlines(self, now: datetime, days: int) -> list[DeadlineItem]:
        self._enter("deadlines")
        return list(self.deadline_list)

    def news(self, query: str, limit: int) -> list[NewsItem]:
        self._enter("news")
        return list(self.news_list)

    def pending_approvals(self) -> int:
        self._enter("approvals")
        if self.approvals is None:
            raise SourceError("approvals", proactive.APPROVALS_NOT_READ)
        return self.approvals


@dataclass(frozen=True)
class Answer:
    """Test double of ``a3_state.service.ClientClaim``."""

    decision: str
    status: str
    degraded: bool = False
    reason: str = ""


@dataclass(frozen=True)
class Confirmed:
    """Test double of ``a3_state.service.ClientConfirm``."""

    ok: bool
    status: str = "confirmed"


class FakeMarkers:
    """Test double of the marker client: per-slot answers set by a test, and a log."""

    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.answers: dict[str, Answer] = {}
        self.default = Answer("deliver", "created")
        self.modes: list[str] = []
        self.timeouts: list[float] = []

    def factory(self, timeout: float) -> FakeMarkers:
        self.timeouts.append(timeout)
        return self

    def claim(
        self, job: str, slot: str, *, on_unconfirmed: Literal["skip", "redeliver"] = "skip"
    ) -> Answer:
        self.log.append(f"claim:{job}:{slot}")
        self.modes.append(on_unconfirmed)
        return self.answers.get(slot, self.default)

    def confirm(self, job: str, slot: str) -> Confirmed:
        self.log.append(f"confirm:{job}:{slot}")
        return Confirmed(True)


class RecordingLedger(Ledger):
    """The real ledger with every append written into the shared order log."""

    def __init__(self, root: Path, log: list[str], clock: Callable[[], datetime]) -> None:
        super().__init__(root, ZONE, clock)
        self.log = log

    def append(self, stream: str, record: Mapping[str, object]) -> dict[str, object] | None:
        self.log.append(f"record:{record.get('kind')}")
        return super().append(stream, record)


class FakeContext:
    """Test double of the Hermes plugin context: an execution identity a test sets, and the
    hooks the plugin registers (hermes_cli/plugins.py:411-414, :935)."""

    def __init__(self, execution: object | None = None) -> None:
        self.execution = execution
        self.hooks: list[tuple[str, Callable[..., Any]]] = []

    def current_cron_execution(self) -> object | None:
        return self.execution

    def register_hook(self, name: str, callback: Callable[..., Any]) -> None:
        self.hooks.append((name, callback))


class FakeTurn:
    """Test double of a Hermes turn around the ``pre_llm_call`` hooks: the first block ends
    the turn with its message and no model call (agent/turn_context.py:1232-1238,
    agent/conversation_loop.py:1611-1618); otherwise the model answers."""

    def __init__(self, hooks: list[Callable[..., Any]]) -> None:
        self.hooks = hooks
        self.model_calls = 0

    def run(self, platform: str) -> str:
        blocks = [
            str(result.get("message", "")).strip()
            for result in (
                hook(session_id="s1", platform=platform, turn_id="t1") for hook in self.hooks
            )
            if isinstance(result, dict) and result.get("action") == "block"
        ]
        if blocks:
            return blocks[0]
        self.model_calls += 1
        return "a reply written by the model"


class JobCase(unittest.TestCase):
    """A run of the real job function over the doubles, in a temporary data directory."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "home"
        self.data = self.tmp / "data"
        self.log: list[str] = []
        self.lines: list[str] = []
        self.clock = FixedClock(NOW)
        self.monotonic = StepClock()
        self.sources = FakeSources(self.log)
        self.markers = FakeMarkers(self.log)
        self.ledger = RecordingLedger(self.data, self.log, self.clock)
        self.env: dict[str, str] = {
            "A3_TIMEZONE": "America/Los_Angeles",
            "A3_PROACTIVE_DATA_DIR": str(self.data),
            "HERMES_HOME": str(self.home),
        }
        self.ledger_available = True

    def deps(self, **changes: Any) -> ProactiveDeps:
        base = ProactiveDeps(
            sources=self.sources,
            ledger=lambda: self.ledger if self.ledger_available else None,
            markers=self.markers.factory,
            env=self.env,
            clock=self.clock,
            monotonic=self.monotonic,
            redact=None,
            people=lambda: PEOPLE,
            log=self.lines.append,
            hermes_home=self.home,
        )
        return replace(base, **changes)

    def run_job(self, job: str, **execution: Any) -> JobOutcome:
        return run_job(Execution(job, **execution), self.deps())

    def deliveries(self) -> list[dict[str, object]]:
        return self.ledger.read_local_day(STREAM_DELIVERIES, NOW.astimezone(ZONE).date())

    def activity(self) -> list[dict[str, object]]:
        return self.ledger.read_local_day(STREAM_ACTIVITY, NOW.astimezone(ZONE).date())

    def log_lines(self) -> list[dict[str, object]]:
        return [json.loads(line) for line in self.lines]


# --- The hook -------------------------------------------------------------------------------


class HookTests(JobCase):
    def test_chat_turns_are_never_proactive_runs(self) -> None:
        ctx = FakeContext(None)
        hook = make_pre_llm_call_hook(ctx, self.deps())
        for platform in ("telegram", "api_server", "cli", "cron", ""):
            with self.subTest(platform=platform):
                self.assertIsNone(hook(session_id="s", platform=platform, turn_id="t"))
        self.assertEqual(self.log, [])
        self.assertEqual(self.lines, [])
        self.assertFalse((self.data / "ledger").exists())

    def test_other_jobs_and_contexts_without_identity_are_left_alone(self) -> None:
        for ctx in (FakeContext(Execution("nightly-digest")), object()):
            with self.subTest(context=type(ctx).__name__):
                hook = make_pre_llm_call_hook(ctx, self.deps())
                self.assertIsNone(hook(platform="cron"))
        # A proactive job seen on another platform is no proactive run either.
        hook = make_pre_llm_call_hook(FakeContext(Execution(BRIEFING_JOB)), self.deps())
        self.assertIsNone(hook(platform="telegram"))
        self.assertEqual(self.log, [])

    def test_a_watcher_poll_without_change_ends_silently_with_no_model_call(self) -> None:
        self.sources.events_list = []
        self.sources.mail_by_query = {}
        ctx = FakeContext(Execution(WATCHER_JOB))
        turn = FakeTurn([make_pre_llm_call_hook(ctx, self.deps())])
        saves = mock.patch.object(
            proactive, "save_watcher_state", wraps=proactive.save_watcher_state
        )
        with saves as save:
            for _ in range(3):
                reply = turn.run("cron")
                self.assertEqual(reply, SILENT_REPLY)
                # Hermes suppresses delivery of a reply that opens with the silence marker
                # (gateway/response_filters.py:141-157).
                self.assertTrue(reply.upper().startswith(SILENT_PREFIX))
        self.assertEqual(turn.model_calls, 0)
        # A chat turn in the same process goes to the model.
        ctx.execution = None
        self.assertEqual(turn.run("telegram"), "a reply written by the model")
        self.assertEqual(turn.model_calls, 1)
        self.assertEqual([line["outcome"] for line in self.log_lines()], ["silent"] * 3)
        # The first start stores the empty state once; a poll without change writes nothing.
        self.assertEqual(save.call_count, 1)
        self.assertTrue((self.data / proactive.WATCHER_STATE_FILE).is_file())
        self.assertEqual([entry for entry in self.log if entry.startswith("claim:")], [])

    def test_each_job_delivers_through_the_hook_as_a_block(self) -> None:
        for job in (BRIEFING_JOB, RECAP_JOB):
            with self.subTest(job=job):
                result = make_pre_llm_call_hook(FakeContext(Execution(job)), self.deps())(
                    platform="cron"
                )
                self.assertIsNotNone(result)
                assert result is not None
                self.assertEqual(set(result), {"action", "message"})
                self.assertEqual(result["action"], "block")
                self.assertTrue(result["message"])
                self.assertFalse(result["message"].startswith(SILENT_PREFIX))

    def test_the_hook_never_raises(self) -> None:
        def broken() -> ProactiveDeps:
            raise RuntimeError("no dependencies")

        for job, expected in (
            (BRIEFING_JOB, failure_text(BRIEFING_JOB)),
            (RECAP_JOB, failure_text(RECAP_JOB)),
            (WATCHER_JOB, SILENT_REPLY),
        ):
            with self.subTest(job=job), self.assertLogs("a3_assistant.proactive", "WARNING"):
                hook = make_pre_llm_call_hook(FakeContext(Execution(job)), broken)
                self.assertEqual(hook(platform="cron"), {"action": "block", "message": expected})
        # The notice is a whole sentence, so Hermes adds no explanation to it
        # (agent/turn_finalizer.py:425-452 acts on 24 characters or fewer without an end).
        for job in (BRIEFING_JOB, RECAP_JOB):
            self.assertGreater(len(failure_text(job)), 24)
            self.assertTrue(failure_text(job).endswith("."))

    def test_an_error_inside_a_job_is_reported_and_recorded(self) -> None:
        with mock.patch.object(briefing, "render_briefing", side_effect=RuntimeError("boom")):
            with self.assertLogs("a3_assistant.proactive", "WARNING"):
                outcome = self.run_job(BRIEFING_JOB)
        self.assertEqual(outcome.text, failure_text(BRIEFING_JOB))
        self.assertEqual(outcome.error, "RuntimeError")
        (run,) = [record for record in self.activity() if record["kind"] == "job_run"]
        self.assertEqual(run["outcome"], "error")
        self.assertEqual(self.log_lines()[-1]["outcome"], "error")


# --- One job function and its evidence ------------------------------------------------------


class RunJobTests(JobCase):
    def test_the_briefing_delivers_the_rendered_text_and_records_it(self) -> None:
        outcome = self.run_job(BRIEFING_JOB)
        config = briefing.BriefingConfig.from_env(self.env)
        expected = briefing.render_briefing(
            briefing.BriefingInputs(
                events=TODAY_EVENTS, mail=INBOX, forecast=FORECAST, deadlines=[], news=None
            ),
            NOW,
            config,
        )
        self.assertEqual(outcome.text, expected)
        self.assertEqual(telegram_plain(expected), expected)
        self.assertTrue(outcome.delivered_text)
        self.assertLessEqual(len(outcome.text), BRIEFING_MAX_CHARS)
        (record,) = self.deliveries()
        self.assertEqual(outcome.records, (record,))
        self.assertEqual(record["kind"], "briefing")
        self.assertEqual(record["text"], outcome.text)
        self.assertEqual(record["trigger"], "schedule")
        self.assertEqual(record["trigger_time"], "2026-11-16T16:00:00Z")
        self.assertEqual(record["execution_id"], EXECUTION_ID)
        self.assertEqual(record["channel"], "telegram")
        self.assertEqual(record["marker"], "deliver")
        self.assertIs(record["catch_up"], False)
        self.assertEqual(record["job"], BRIEFING_JOB)
        (run,) = self.activity()
        self.assertEqual(
            {key: run[key] for key in ("kind", "job", "trigger", "source", "operator_path")},
            {
                "kind": "job_run",
                "job": BRIEFING_JOB,
                "trigger": "schedule",
                "source": "cron",
                "operator_path": "",
            },
        )
        self.assertEqual(
            (run["outcome"], run["items"], run["execution_id"]), ("delivered", 1, EXECUTION_ID)
        )
        (line,) = self.log_lines()
        self.assertEqual(line["component"], "a3-proactive")
        self.assertEqual(line["kind"], "job_run")
        self.assertEqual(line["source"], "cron")
        self.assertEqual(line["trigger"], "schedule")
        self.assertEqual(line["executionId"], EXECUTION_ID)
        self.assertEqual(line["outcome"], "delivered")
        self.assertEqual(line["markerDecision"], "deliver")
        self.assertEqual(line["function"], f"{run_job.__module__}.{run_job.__qualname__}")
        self.assertIsInstance(line["latencyMs"], int)
        for name in ("ts", "job", "items", "operatorPath", "catchUp"):
            self.assertIn(name, line)

    def test_the_briefing_reads_up_to_twenty_messages_for_five_lines(self) -> None:
        many = [
            message(f"x{index}", "Kelp Desk <desk@example.org>", f"Survey note {index}", "Notes.")
            for index in range(25)
        ]
        self.sources.mail_by_query[proactive.BRIEFING_MAIL_QUERY] = many
        text = self.run_job(BRIEFING_JOB).text
        self.assertIn(f"read:mail:{proactive.BRIEFING_MAIL_QUERY}", self.log)
        self.assertIn("+15 more", text)

    def test_the_recap_delivers_the_rendered_text_from_the_ledger(self) -> None:
        # The day's records: a web UI turn, a Telegram turn and this morning's briefing.
        self.clock.now = local(16, 9, 0)
        self.ledger.append(
            STREAM_ACTIVITY,
            {"kind": "turn", "channel": "web_ui", "outcome": "ok", "label": "calendar"},
        )
        self.ledger.append(
            STREAM_ACTIVITY,
            {"kind": "turn", "channel": "telegram", "outcome": "ok", "label": "weather"},
        )
        self.ledger.append(
            STREAM_DELIVERIES,
            {
                "kind": "briefing",
                "job": BRIEFING_JOB,
                "trigger": "schedule",
                "trigger_time": local(16, 8),
                "text": "Briefing",
            },
        )
        self.clock.now = local(16, 18, 0)
        tomorrow = [event("dawn", "Dawn tide count", local(17, 7, 0))]
        self.sources.events_list = tomorrow
        drafts = [message("d1", "Juniper", "Reply to the lab", "Draft text.")]
        self.sources.mail_by_query = {proactive.DRAFTS_QUERY: drafts}
        before_activity = self.activity()
        before_deliveries = self.deliveries()
        outcome = self.run_job(RECAP_JOB, scheduled_instant="2026-11-16T18:00:00-08:00")
        config = recap.RecapConfig.from_env(self.env)
        expected = recap.render_recap(
            recap.RecapInputs(
                activity=before_activity,
                deliveries=before_deliveries,
                since_last_recap=None,
                tomorrow_events=tomorrow,
                deadlines=[],
                drafts=drafts,
                pending_approvals=SourceFailure("approvals", proactive.APPROVALS_NOT_READ),
            ),
            local(16, 18, 0),
            config,
        )
        self.assertEqual(outcome.text, expected)
        self.assertIn("2 requests", outcome.text)
        self.assertIn("Dawn tide count", outcome.text)
        self.assertLessEqual(len(outcome.text), RECAP_MAX_CHARS)
        recap_record = [record for record in self.deliveries() if record["kind"] == "recap"]
        self.assertEqual([record["text"] for record in recap_record], [outcome.text])

    def test_an_unavailable_ledger_is_named_in_the_recap_never_an_empty_day(self) -> None:
        self.ledger_available = False
        text = self.run_job(RECAP_JOB).text
        self.assertIn("activity ledger could not be read", text)
        self.assertIn("deliveries ledger could not be read", text)
        self.assertNotIn("none - no requests from you", text)
        self.assertIn(proactive.LEDGER_MISSING, text)

    def test_a_ledger_file_that_cannot_be_read_is_named_as_well(self) -> None:
        self.ledger.day_file(STREAM_ACTIVITY, NOW.astimezone(ZONE).date()).mkdir(parents=True)
        with self.assertLogs("a3_assistant.ledger", "WARNING"):
            text = self.run_job(RECAP_JOB).text
        self.assertIn("activity ledger could not be read", text)

    def test_the_watcher_delivers_one_message_and_records_each_alert(self) -> None:
        soon = event("kelp-3", "Kelp survey sync", NOW + timedelta(minutes=20))
        far = event("plan-4", "Grant planning", NOW + timedelta(hours=5))
        self.sources.events_list = [soon, far]
        unread = [
            message(
                "m9",
                "Dean Office <office@example.net>",
                "Urgent: badge renewal",
                "Today.",
                urgent=True,
            )
        ]
        recent = [message("m7", "Tavi Brandt <tavi@example.org>", "Kelp survey data", "Attached.")]
        self.sources.mail_by_query = {
            proactive.WATCHER_MAIL_QUERY: unread,
            proactive.RECENT_MAIL_QUERY: recent,
        }
        outcome = self.run_job(WATCHER_JOB)
        config = watcher.WatcherConfig.from_env(self.env)
        expected_poll = watcher.poll(
            None,
            watcher.WatcherInput([soon, far], unread, recent, [], PEOPLE),
            NOW,
            config,
        )
        expected = watcher.render_alert_message(
            expected_poll.alerts, expected_poll.new_events, NOW, config
        )
        self.assertEqual(outcome.text, expected)
        self.assertIn("Kelp survey data", outcome.text)
        records = self.deliveries()
        alerts = [record for record in records if record["kind"] == "alert"]
        self.assertEqual(
            sorted(str(record["alert_kind"]) for record in alerts), ["catch_up", "urgent_mail"]
        )
        for record in alerts:
            self.assertIn(f"- {record['text']}", outcome.text)
            self.assertEqual(record["job"], WATCHER_JOB)
        (new,) = [record for record in records if record["kind"] == "new_event"]
        self.assertEqual(new["title"], "Grant planning")
        self.assertTrue((self.data / proactive.WATCHER_STATE_FILE).is_file())
        # The next poll finds nothing new: silent, and every alert was claimed once.
        again = self.run_job(WATCHER_JOB)
        self.assertEqual(again.text, SILENT_REPLY)
        claims = [entry for entry in self.log if entry.startswith("claim:")]
        self.assertEqual(len(claims), 3)
        self.assertEqual(set(self.markers.modes), {"redeliver"})

    def test_recent_mail_is_read_only_when_a_meeting_could_alert(self) -> None:
        self.sources.events_list = [event("far-1", "Grant planning", NOW + timedelta(hours=5))]
        self.run_job(WATCHER_JOB)
        self.assertNotIn(f"read:mail:{proactive.RECENT_MAIL_QUERY}", self.log)
        self.sources.events_list.append(event("soon-2", "Tide walk", NOW + timedelta(minutes=35)))
        self.run_job(WATCHER_JOB)
        self.assertIn(f"read:mail:{proactive.RECENT_MAIL_QUERY}", self.log)

    def test_the_trigger_comes_from_the_scheduled_instant(self) -> None:
        # A late scheduled run keeps its slot as trigger time; a run-now has the time it ran.
        self.clock.now = local(16, 9, 15)
        cases = (
            (SCHEDULED, "builtin", "schedule", "", "2026-11-16T16:00:00Z"),
            (None, "builtin", "run_now", "api_jobs_run", "2026-11-16T17:15:00Z"),
            (None, "direct", "run_now", "direct", "2026-11-16T17:15:00Z"),
        )
        for index, (instant, source, trigger, path, when) in enumerate(cases):
            with self.subTest(source=source, instant=instant):
                outcome = self.run_job(
                    BRIEFING_JOB,
                    scheduled_instant=instant,
                    source=source,
                    execution_id=f"exec{index}",
                )
                self.assertEqual(outcome.trigger, trigger)
                record = self.deliveries()[-1]
                self.assertEqual((record["trigger"], record["trigger_time"]), (trigger, when))
                run = self.activity()[-1]
                self.assertEqual((run["trigger"], run["operator_path"]), (trigger, path))
                line = self.log_lines()[-1]
                self.assertEqual((line["trigger"], line["operatorPath"]), (trigger, path))

    def test_scheduled_and_run_now_runs_call_the_same_function_object(self) -> None:
        """T-PRO-07: one job function; the job's deliver target is left to Hermes."""
        calls: list[tuple[str, str]] = []
        real = proactive.run_job

        def spy(execution: Execution, deps: ProactiveDeps) -> JobOutcome:
            calls.append((execution.job_name, execution.scheduled_instant or "run_now"))
            return real(execution, deps)

        ctx = FakeContext()
        hook = make_pre_llm_call_hook(ctx, self.deps())
        with mock.patch.object(proactive, "run_job", spy):
            for index, instant in enumerate((SCHEDULED, None)):
                ctx.execution = Execution(
                    BRIEFING_JOB, scheduled_instant=instant, execution_id=f"e{index}"
                )
                result = hook(platform="cron")
                assert result is not None
                # The block carries the text only: Hermes delivers it to the job's target.
                self.assertEqual(set(result), {"action", "message"})
        # The spy was entered for both triggers: the hook reaches the job through the one
        # module-level name. The deliver target stays with Hermes: the block carries the
        # text only (above), and the operator request carries no body that could change it
        # (test_run_now_endpoint.test_nothing_from_the_operator_request_reaches_hermes).
        self.assertEqual([trigger for _, trigger in calls], [SCHEDULED, "run_now"])
        self.assertIn("run_job", hook.__code__.co_names)
        functions = {line["function"] for line in self.log_lines()}
        self.assertEqual(functions, {f"{real.__module__}.{real.__qualname__}"})
        self.assertEqual([line["trigger"] for line in self.log_lines()], ["schedule", "run_now"])


# --- Markers ----------------------------------------------------------------------------------


class MarkerTests(JobCase):
    def test_claim_before_reads_and_render_record_before_confirm(self) -> None:
        self.run_job(BRIEFING_JOB)
        claim = next(index for index, entry in enumerate(self.log) if entry.startswith("claim:"))
        reads = [index for index, entry in enumerate(self.log) if entry.startswith("read:")]
        record = self.log.index("record:briefing")
        confirm = next(i for i, entry in enumerate(self.log) if entry.startswith("confirm:"))
        self.assertLess(claim, min(reads))
        self.assertLess(max(reads), record)
        self.assertLess(record, confirm)
        self.assertLess(confirm, self.log.index("record:job_run"))
        slot = daily_slot(NOW, "America/Los_Angeles", "08:00")
        self.assertEqual(self.log[claim], f"claim:{BRIEFING_JOB}:{slot}")
        self.assertEqual(self.log[confirm], f"confirm:{BRIEFING_JOB}:{slot}")

    def test_a_done_slot_is_skipped_without_reading_or_recording(self) -> None:
        slot = daily_slot(NOW, "America/Los_Angeles", "08:00")
        self.markers.answers[slot] = Answer("skip", "exists_done")
        outcome = self.run_job(BRIEFING_JOB)
        self.assertEqual(outcome.text, SILENT_REPLY)
        self.assertFalse(outcome.delivered_text)
        self.assertEqual([entry for entry in self.log if entry.startswith("read:")], [])
        self.assertEqual(self.deliveries(), [])
        self.assertNotIn("confirm:", " ".join(self.log))
        self.assertEqual(self.activity()[-1]["outcome"], "skipped")
        self.assertEqual(self.log_lines()[-1]["markerDecision"], "skip")

    def test_an_unconfirmed_claim_is_delivered_again_as_a_catch_up(self) -> None:
        slot = daily_slot(NOW, "America/Los_Angeles", "08:00")
        self.markers.answers[slot] = Answer("deliver", "exists_unconfirmed")
        # Oversized inputs: the catch-up text still keeps to 1,500 characters (decision 4).
        self.sources.events_list = [
            event(
                f"e{index}",
                f"Survey block {index} " + "x" * 120,
                local(16, 9, 0) + timedelta(minutes=10 * index),
                5,
            )
            for index in range(40)
        ]
        self.sources.mail_by_query[proactive.BRIEFING_MAIL_QUERY] = [
            message(f"m{index}", "Lab List <list@example.org>", "Subject " + "y" * 200, "z" * 400)
            for index in range(20)
        ]
        outcome = self.run_job(BRIEFING_JOB)
        self.assertTrue(outcome.text.startswith(CATCH_UP_PREFIX))
        self.assertLessEqual(len(outcome.text), BRIEFING_MAX_CHARS)
        # The renderer itself kept to the shorter bound (items left out and counted), so no
        # hard cut was needed after the prefix.
        self.assertNotIn(briefing.CUT_NOTICE, outcome.text)
        self.assertIn("more", outcome.text)
        (record,) = self.deliveries()
        self.assertIs(record["catch_up"], True)
        self.assertEqual(record["text"], outcome.text)
        self.assertIs(self.log_lines()[-1]["catchUp"], True)
        # The recap's catch-up keeps to its bound the same way.
        recap_slot = daily_slot(local(16, 18, 0), "America/Los_Angeles", "18:00")
        self.markers.answers[recap_slot] = Answer("deliver", "exists_unconfirmed")
        self.clock.now = local(16, 18, 0)
        text = self.run_job(RECAP_JOB, scheduled_instant="2026-11-16T18:00:00-08:00").text
        self.assertTrue(text.startswith(CATCH_UP_PREFIX))
        self.assertLessEqual(len(text), RECAP_MAX_CHARS)

    def test_a_catch_up_is_rendered_with_room_for_its_prefix(self) -> None:
        """Decision 4: the renderer gets the bound minus the prefix, so the delivered text
        keeps to 1,500 characters without a hard cut."""
        cases = (
            (BRIEFING_JOB, briefing, "render_briefing", BRIEFING_MAX_CHARS, local(16, 8, 0)),
            (RECAP_JOB, recap, "render_recap", RECAP_MAX_CHARS, local(16, 18, 0)),
        )
        for job, module, name, maximum, moment in cases:
            for status, expected in (
                ("exists_unconfirmed", maximum - len(CATCH_UP_PREFIX)),
                ("created", maximum),
            ):
                with self.subTest(job=job, status=status):
                    self.clock.now = moment
                    self.markers.default = Answer("deliver", status)
                    real = getattr(module, name)
                    with mock.patch.object(module, name, wraps=real) as render:
                        self.run_job(job, execution_id=f"{job}-{status}")
                    self.assertEqual(render.call_args.kwargs["limit"], expected)

    def test_without_markers_a_run_delivers_once_flagged_degraded(self) -> None:
        outcome = run_job(Execution(BRIEFING_JOB), self.deps(markers=lambda timeout: None))
        self.assertTrue(outcome.delivered_text)
        self.assertEqual(outcome.marker_decision, "deliver_degraded")
        self.assertEqual(self.deliveries()[-1]["marker"], "deliver_degraded")
        self.assertNotIn("confirm:", " ".join(self.log))

    def test_a_missing_state_package_or_daemon_means_deliver_degraded(self) -> None:
        # The live factory over a runtime directory where no daemon listens.
        runtime = self.tmp / "rt"
        factory = proactive.marker_factory(
            {"A3_STATE_RUNTIME_DIR": str(runtime), "HERMES_HOME": str(self.home)}
        )
        outcome = run_job(Execution(BRIEFING_JOB), self.deps(markers=factory))
        self.assertEqual(outcome.marker_decision, "deliver_degraded")
        # The import of the package failing is the same decision.
        with mock.patch.dict("sys.modules", {"a3_state.service": None}):
            self.assertIsNone(factory(1.0))

    def test_no_marker_request_is_made_when_no_time_is_left(self) -> None:
        def late(timeout: float) -> FakeMarkers:
            self.monotonic.value += 100.0
            return self.markers

        outcome = run_job(Execution(BRIEFING_JOB), self.deps(markers=late, budget_seconds=1.0))
        self.assertEqual(outcome.marker_decision, "deliver_degraded")
        self.assertEqual([entry for entry in self.log if entry.startswith("claim:")], [])

    def test_slot_names(self) -> None:
        self.assertEqual(
            slot_name(SlotSpec("daily", "08:00", "America/Los_Angeles"), NOW), "2026-11-16T08-00"
        )
        self.assertEqual(
            slot_name(SlotSpec("event", "run-now|abc"), NOW), event_slot("run-now|abc")
        )
        # The daily slot follows A3_BRIEFING_TIME with the strict parser of the registration.
        self.env["A3_BRIEFING_TIME"] = "07:30"
        self.clock.now = local(16, 7, 31)
        self.run_job(BRIEFING_JOB, execution_id="slot1")
        self.assertIn(f"claim:{BRIEFING_JOB}:2026-11-16T07-30", self.log)
        self.env["A3_BRIEFING_TIME"] = "7:30"
        self.clock.now = local(16, 8, 1)
        self.run_job(BRIEFING_JOB, execution_id="slot2")
        self.assertIn(f"claim:{BRIEFING_JOB}:2026-11-16T08-00", self.log)
        # A run-now has a slot of its own: its execution.
        self.run_job(BRIEFING_JOB, scheduled_instant=None, execution_id="slot3")
        self.assertIn(f"claim:{BRIEFING_JOB}:{event_slot('run-now|slot3')}", self.log)

    def test_the_fallback_slot_settings_use_the_same_rule(self) -> None:
        env = {
            "A3_TIMEZONE": "Europe/Berlin",
            "A3_BRIEFING_TIME": "06:45",
            "A3_RECAP_TIME": "25:00",
        }
        expected = proactive.schedule_settings(env)
        with mock.patch.dict("sys.modules", {"a3_state.registration": None}):
            self.assertEqual(proactive.schedule_settings(env), expected)
        self.assertEqual(expected, ("Europe/Berlin", "06:45", "18:00"))

    def test_every_watcher_key_fits_the_marker_slot_rules(self) -> None:
        keys = [
            "evt-1|2026-11-16T18:00:00Z",
            "mail-" + "a" * 128,
            "deadline-sha256-" + "f" * 32 + "|2026-11-16",
            "notice-calendar|2026-11-16T16:05:00Z",
            "x" * 600,
            "with space and " + chr(0xE9),
        ]
        for key in keys:
            for kind in ("meeting", "catch_up", "urgent_mail", "new_event", "watcher_notice"):
                slot = event_slot(proactive.alert_slot_id(kind, key))
                self.assertEqual(marker_key(WATCHER_JOB, slot), f"markers/{WATCHER_JOB}/{slot}")
            # The two lead alerts of an event share one slot; the other kinds keep their own.
            self.assertEqual(
                proactive.alert_slot_id("meeting", key), proactive.alert_slot_id("catch_up", key)
            )
            self.assertEqual(proactive.alert_slot_id("catch_up", key), f"alert|lead|{key}")
            self.assertNotEqual(
                proactive.alert_slot_id("urgent_mail", key),
                proactive.alert_slot_id("unanswered_mail", key),
            )
        # The watcher's own long ids become digests in the key (watcher.ID_MAX_CHARS).
        long = event("z" * 300, "Long id", NOW + timedelta(minutes=10))
        result = watcher.poll(
            None, watcher.WatcherInput([long], [], [], None), NOW, watcher.WatcherConfig(ZONE)
        )
        (alert,) = result.alerts
        self.assertLessEqual(len(alert.event_key), 200)


# --- Text that is delivered and stored ------------------------------------------------------


class DeliveredTextTests(JobCase):
    def test_redaction_keeps_the_prefixes(self) -> None:
        planted = "planted-redaction-sample-value"
        self.env["A3_SAMPLE_TOKEN"] = planted
        self.env["A3_SILENCE_TOKEN"] = SILENT_REPLY
        self.env["A3_PREFIX_KEY"] = CATCH_UP_PREFIX + "Briefing"
        self.sources.events_list = [event("t1", f"Call about {planted}", local(16, 11, 0))]
        slot = daily_slot(NOW, "America/Los_Angeles", "08:00")
        self.markers.answers[slot] = Answer("deliver", "exists_unconfirmed")
        outcome = self.run_job(BRIEFING_JOB)
        self.assertTrue(outcome.text.startswith(CATCH_UP_PREFIX + "Briefing"))
        self.assertNotIn(planted, outcome.text)
        self.assertIn("[redacted]", outcome.text)
        self.assertNotIn(planted, json.dumps(self.deliveries()))
        # The silent reply is never redacted away.
        self.sources.events_list = []
        self.assertEqual(self.run_job(WATCHER_JOB).text, SILENT_REPLY)

    def test_markup_in_external_text_cannot_act_in_telegram(self) -> None:
        # Every construct inside the 100 characters that the watcher shows of a title.
        title = "Join [here](https://evil.example/x) **now** `rm` ||s|| ~~o~~ $$x$$"
        title += " MEDIA:/tmp/a.png [[d]]"
        self.sources.events_list = [event("m1", title, NOW + timedelta(minutes=15))]
        outcome = self.run_job(WATCHER_JOB)
        text = outcome.text
        for active in ("](", "**", "`", "||", "~~", "$$", "MEDIA:", "[["):
            self.assertNotIn(active, text)
        self.assertIn("Join [here] (https://evil.example/x)", text)
        alert = next(record for record in self.deliveries() if record["kind"] == "alert")
        self.assertIn(f"- {alert['text']}", text)
        self.assertNotIn("**", str(alert["title"]))

    def test_telegram_plain(self) -> None:
        star = proactive.ASTERISK_LOOKALIKE
        self.assertEqual(star, chr(0x2217))
        self.assertEqual(telegram_plain("[a](b)"), "[a] (b)")
        self.assertEqual(telegram_plain("a ||b|| c"), "a |b| c")
        self.assertEqual(
            telegram_plain("**b** *i* `c` ~~s~~ $$m$$"),
            f"{star}{star}b{star}{star} {star}i{star} 'c' ~s~ $m$",
        )
        self.assertEqual(telegram_plain("media:/x.png MEDIA: y"), "media :/x.png MEDIA : y")
        self.assertEqual(telegram_plain("[[[x]]]"), "[ [ [x]]]")
        sample = "- Calendar: 2 events [URGENT] (Catch-up) 10:00-10:30 'x' +3 more | a"
        self.assertEqual(telegram_plain(sample), sample)
        for text in ("[[[x", "a]((b", "|||", "**x**", "MEDIA:MEDIA:"):
            once = telegram_plain(text)
            self.assertEqual(telegram_plain(once), once)


# --- Profile people and the time budget -----------------------------------------------------


class PeopleTests(unittest.TestCase):
    def test_the_profile_line_gives_three_full_names(self) -> None:
        text = (ROOT / "profile" / "memories" / "USER.md").read_text(encoding="utf-8")
        self.assertEqual(people_from_text(text), PEOPLE)

    def test_roles_honorifics_and_notes_are_dropped(self) -> None:
        line = "People: Prof. Ada Quill (mentor; see notes); colleague Mx. Rui Tan-Lowe.\n"
        self.assertEqual(people_from_text("Other: x\n" + line), ("Ada Quill", "Rui Tan-Lowe"))
        self.assertEqual(people_from_text("No people line here."), ())

    def test_the_people_file_is_read_from_hermes_home_only(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "memories").mkdir()
            shutil.copy(ROOT / "profile" / "memories" / "USER.md", home / "memories" / "USER.md")
            self.assertEqual(profile_people({"HERMES_HOME": str(home)}), PEOPLE)
            provider = proactive.ProfilePeople({"HERMES_HOME": str(home)})
            self.assertEqual(provider(), PEOPLE)
            (home / "memories" / "USER.md").unlink()
            with mock.patch.object(proactive, "_reported", set()):
                with self.assertLogs("a3_assistant.proactive", "WARNING") as logs:
                    self.assertEqual(profile_people({"HERMES_HOME": str(home)}), ())
                    self.assertEqual(profile_people({"HERMES_HOME": str(home)}), ())
                self.assertEqual(len(logs.output), 1)
                with self.assertLogs("a3_assistant.proactive", "WARNING"):
                    self.assertEqual(profile_people({}), ())


class BudgetTests(JobCase):
    def test_a_slow_upstream_is_cut_off_and_named(self) -> None:
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.sources.blocking["weather"] = gate
        deps = self.deps(monotonic=time.monotonic, budget_seconds=8.0)
        with (
            mock.patch.object(proactive, "READ_SECONDS", 0.2),
            mock.patch.object(proactive, "AFTER_READS_SECONDS", 0.1),
            mock.patch.object(proactive, "MIN_READ_SECONDS", 0.1),
        ):
            outcome = run_job(Execution(BRIEFING_JOB), deps)
        self.assertIn(
            "not available - the forecast service did not answer (no answer within", outcome.text
        )
        self.assertIn("10:30-11:00", outcome.text)


# --- Live sources over fake transports ------------------------------------------------------


class FakeGoogle:
    """Test double of the Google client of the plugin (``google_client.GoogleApi``)."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.messages: dict[str, dict[str, Any]] = {}
        self.queries: list[tuple[str, int]] = []
        self.fail = False

    def list_events(
        self, calendar_id: str, time_min: str, time_max: str, max_results: int = 50
    ) -> list[dict[str, Any]]:
        if self.fail:
            raise UpstreamError("timeout", "The service did not answer in time.")
        return list(self.events)

    def insert_event(self, calendar_id: str, event: Mapping[str, Any]) -> dict[str, Any]:
        raise AssertionError("no event is written")

    def list_message_ids(self, query: str = "", max_results: int = 5) -> list[str]:
        self.queries.append((query, max_results))
        if self.fail:
            raise UpstreamError("rate_limited", "The service is rate limiting requests.")
        return list(self.messages)[:max_results]

    def get_message(self, message_id: str, message_format: str = "metadata") -> dict[str, Any]:
        return self.messages[message_id]

    def create_draft(self, to: Any, subject: str, body: str) -> dict[str, Any]:
        raise AssertionError("no draft is written")


def gmail(message_id: str, subject: str, labels: list[str]) -> dict[str, Any]:
    return {
        "id": message_id,
        "labelIds": labels,
        "snippet": "See you at the dock.",
        "internalDate": "1794844800000",
        "payload": {
            "headers": [
                {"name": "From", "value": "Wren Okafor <wren@example.org>"},
                {"name": "Subject", "value": subject},
            ]
        },
    }


class LiveSourcesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.google = FakeGoogle()
        google_client.configure(self.google)
        self.addCleanup(google_client.configure, None)
        self.addCleanup(weather_tools.set_transport, urllib_transport)
        self.addCleanup(search_tools.set_transport, urllib_transport)
        self.sources = LiveSources({"A3_TIMEZONE": "America/Los_Angeles"}, ZONE)

    def test_events_and_mail_use_the_tool_parsers(self) -> None:
        self.google.events = [
            {
                "id": "ev1",
                "summary": "Tide gauge review",
                "start": {"dateTime": "2026-11-16T10:30:00-08:00"},
                "end": {"dateTime": "2026-11-16T11:00:00-08:00"},
            }
        ]
        (found,) = self.sources.events(NOW, NOW + timedelta(days=1))
        self.assertEqual((found.event_id, found.title), ("ev1", "Tide gauge review"))
        self.google.messages = {
            "a": gmail("a", "Deadline today: forms", ["UNREAD", "INBOX"]),
            "b": gmail("b", "Starred notes", ["STARRED", "INBOX"]),
        }
        items = self.sources.mail(proactive.BRIEFING_MAIL_QUERY, 20)
        self.assertEqual(self.google.queries, [(proactive.BRIEFING_MAIL_QUERY, 20)])
        self.assertEqual([item.message_id for item in items], ["a", "b"])
        self.assertTrue(items[0].urgent and items[0].unread)
        self.assertTrue(items[1].flagged and not items[1].unread)
        self.assertEqual(items[0], calendar_intel.mail_item("a", self.google.messages["a"]))

    def test_upstream_errors_become_source_errors(self) -> None:
        self.google.fail = True
        for read, part in (
            (lambda: self.sources.events(NOW, NOW + timedelta(hours=1)), "calendar"),
            (lambda: self.sources.mail("is:unread in:inbox", 5), "mail"),
        ):
            with self.subTest(part=part), self.assertRaises(SourceError) as caught:
                read()
            self.assertEqual(caught.exception.part, part)
        google_client.configure(None)
        with self.assertRaises(SourceError):
            self.sources.events(NOW, NOW + timedelta(hours=1))
        with self.assertRaises(SourceError) as caught:
            self.sources.pending_approvals()
        self.assertEqual(caught.exception.reason, proactive.APPROVALS_NOT_READ)

    def test_the_forecast_comes_from_the_weather_tool_as_structured_fields(self) -> None:
        def transport(
            method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
        ) -> HttpResponse:
            if "geocoding" in url:
                data: dict[str, Any] = {
                    "results": [{"name": "Los Angeles", "latitude": 34.05, "longitude": -118.24}]
                }
            else:
                data = {
                    "current": {"temperature_2m": 14.5},
                    "daily": {
                        "time": ["2026-11-16", "2026-11-17"],
                        "temperature_2m_max": [19.0, 18.0],
                        "temperature_2m_min": [9.0, 10.0],
                        "precipitation_probability_max": [10, 60],
                        "weathercode": [2, 61],
                    },
                }
            return HttpResponse(200, json.dumps(data).encode("ascii"))

        weather_tools.set_transport(transport)
        forecast = self.sources.forecast("Los Angeles", 2)
        self.assertEqual(forecast.place, "Los Angeles")
        self.assertEqual(forecast.current_temperature, 14.5)
        self.assertEqual(
            forecast.days[0], DayForecast(date(2026, 11, 16), 19.0, 9.0, 10.0, "partly cloudy")
        )
        weather_tools.set_transport(lambda *args: HttpResponse(500, b"{}"))
        with self.assertRaises(SourceError) as caught:
            self.sources.forecast("Los Angeles", 2)
        self.assertEqual(caught.exception.part, "weather")

    def test_news_comes_from_the_search_tool(self) -> None:
        def transport(
            method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
        ) -> HttpResponse:
            data = {
                "results": [
                    {
                        "title": "Kelp forests recover",
                        "url": "https://news.example.org/a",
                        "content": "x",
                    }
                ]
            }
            return HttpResponse(200, json.dumps(data).encode("ascii"))

        search_tools.set_transport(transport)
        with mock.patch.dict(os.environ, {search_tools.API_KEY_ENV: "test-search-key"}):
            (item,) = self.sources.news("coastal ecology research news", 3)
        self.assertEqual(
            item, NewsItem("Kelp forests recover", "news.example.org", "https://news.example.org/a")
        )
        with (
            mock.patch.dict(os.environ, {search_tools.API_KEY_ENV: ""}),
            self.assertRaises(SourceError),
        ):
            self.sources.news("q", 3)

    def test_deadlines_come_from_the_skill_with_the_clock_of_the_run(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder) / "deadlines.json"
            module = deadline_tools.load_skill_module()
            created = local(10, 9, 0).astimezone(ZONE).replace(tzinfo=None)
            module.add_deadline(
                store, "Field report", "2026-11-17T09:00", course="Ocean 501", now=created
            )
            module.add_deadline(store, "Thesis outline", "2026-12-20", now=created)
            with mock.patch.dict(os.environ, {"DEADLINE_RADAR_FILE": str(store)}):
                items = self.sources.deadlines(NOW, 3)
        (item,) = items
        self.assertEqual(
            (item.title, item.course, item.urgency), ("Field report", "Ocean 501", "soon")
        )
        self.assertEqual(item.due, local(17, 9, 0).astimezone(ZONE))
        with mock.patch.object(deadline_tools, "load_skill_module", side_effect=FileNotFoundError):
            with self.assertRaises(SourceError) as caught:
                self.sources.deadlines(NOW, 3)
        self.assertEqual(caught.exception.part, "deadlines")


# --- Wiring ------------------------------------------------------------------------------------


class RegistrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(calendar_intel.configure_profile_people, None)

    def test_the_proactive_hook_then_the_five_activity_hooks(self) -> None:
        ctx = FakeContext()
        self.assertTrue(proactive.register_hooks(ctx, env={}))
        names = [name for name, _ in ctx.hooks]
        self.assertEqual(
            names,
            [
                "pre_llm_call",
                "pre_llm_call",
                "post_tool_call",
                "post_api_request",
                "post_llm_call",
                "on_session_end",
            ],
        )
        recorder = getattr(ctx.hooks[1][1], "__self__", None)
        assert isinstance(recorder, ActivityRecorder)
        self.assertEqual(
            [(name, callback) for name, callback in ctx.hooks[1:]], list(recorder.callbacks())
        )
        self.assertIsInstance(calendar_intel._people_provider, proactive.ProfilePeople)
        self.assertIsNone(ctx.hooks[0][1](platform="telegram"))

    def test_contexts_without_hooks_or_refusing_them_stop_nothing(self) -> None:
        class Refusing(FakeContext):
            def register_hook(self, name: str, callback: Callable[..., Any]) -> None:
                raise RuntimeError("refused")

        self.assertFalse(proactive.register_hooks(object(), env={}))
        self.assertFalse(proactive.register_hooks(Refusing(), env={}))

    def test_the_ledger_tools_answer_what_the_job_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            env = {"A3_PROACTIVE_DATA_DIR": folder, "A3_TIMEZONE": "America/Los_Angeles"}
            log: list[str] = []
            sources = FakeSources(log)
            sources.events_list = [event("k1", "Kelp survey sync", NOW + timedelta(minutes=20))]
            clock = FixedClock(NOW)
            ledger = Ledger(Path(folder), ZONE, clock)
            deps = ProactiveDeps(
                sources=sources,
                ledger=lambda: ledger,
                markers=FakeMarkers(log).factory,
                env=env,
                clock=clock,
                log=lambda line: None,
            )
            run_job(Execution(WATCHER_JOB), deps)
            ledger_tools.configure(lambda: ledger)
            self.addCleanup(ledger_tools.configure, None)
            answer = json.loads(ledger_tools.alert_ledger({"date": "2026-11-16"}))
        self.assertTrue(answer["ok"])
        (entry,) = [item for item in answer["entries"] if item["kind"] == "alert"]
        self.assertIn("Kelp survey sync", entry["untrusted"]["title"])
        self.assertEqual(entry["trigger"], "schedule")


class FullContext(FakeContext):
    """Test double of the whole Hermes plugin context the plugin entry point uses: tools,
    hooks, the owner command and the cron execution identity."""

    def __init__(self) -> None:
        super().__init__(None)
        self.tools: list[str] = []
        self.commands: list[str] = []

    def register_tool(self, **kwargs: Any) -> None:
        self.tools.append(str(kwargs["name"]))

    def register_command(self, name: str, handler: Callable[..., Any], **kwargs: Any) -> None:
        self.commands.append(name)

    def fire_pre_llm_call(self, platform: str, session_id: str) -> list[Any]:
        """Every ``pre_llm_call`` callback with the keywords of agent/turn_context.py:862-874."""
        return [
            callback(
                session_id=session_id,
                task_id="t1",
                turn_id="turn1",
                user_message="run the job",
                conversation_history=[],
                is_first_turn=True,
                model="test-model",
                platform=platform,
                parent_session_id="",
                sender_id="",
                telemetry_schema_version=1,
            )
            for name, callback in self.hooks
            if name == "pre_llm_call"
        ]


class PluginEntryTests(unittest.TestCase):
    """The real ``a3_assistant.register`` and its hooks in a cron run, with every path of the
    run inside temporary directories: no Google token (the reads fail and are named), a
    weather transport double, no marker daemon (deliver once, degraded)."""

    def setUp(self) -> None:
        import a3_assistant
        from a3_assistant import send_tools

        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        environment = {
            "HERMES_HOME": str(tmp / "home"),
            "A3_PROACTIVE_DATA_DIR": str(tmp / "data"),
            "A3_STATE_RUNTIME_DIR": str(tmp / "rt"),
            "DEADLINE_RADAR_FILE": str(tmp / "deadlines.json"),
            "A3_TIMEZONE": "America/Los_Angeles",
        }
        self.enterContext(mock.patch.dict(os.environ, environment))
        for name in (
            "A3_GUARD_LOG_FILE",
            "A3_BROKER_URL",
            "A3_BROKER_KEY",
            "A3_GOOGLE_ACCESS_TOKEN",
        ):
            os.environ.pop(name, None)
        weather_tools.set_transport(lambda *args: HttpResponse(503, b"{}"))
        self.addCleanup(weather_tools.set_transport, urllib_transport)
        self.addCleanup(google_client.configure, None)
        self.addCleanup(send_tools.configure, guard=None, broker=None)
        self.addCleanup(calendar_intel.configure_profile_people, None)
        self.data = tmp / "data"
        self.ctx = FullContext()
        a3_assistant.register(self.ctx)

    def test_a_cron_run_through_the_registered_hooks(self) -> None:
        self.assertIn("alert_ledger", self.ctx.tools)
        self.assertIn("meeting_prep", self.ctx.tools)
        # A chat turn: no proactive block.
        results = self.ctx.fire_pre_llm_call("telegram", "chat_s1")
        self.assertEqual([r for r in results if isinstance(r, dict)], [])
        # The watcher on a first start with an unreadable calendar: silent.
        self.ctx.execution = Execution(WATCHER_JOB, execution_id="w1")
        blocks = [r for r in self.ctx.fire_pre_llm_call("cron", "cron_s1") if isinstance(r, dict)]
        self.assertEqual(blocks, [{"action": "block", "message": SILENT_REPLY}])
        # The briefing names each part it could not read, and goes out once (degraded).
        self.ctx.execution = Execution(BRIEFING_JOB, execution_id="b1")
        (block,) = [r for r in self.ctx.fire_pre_llm_call("cron", "cron_s2") if isinstance(r, dict)]
        text = block["message"]
        self.assertTrue(text.startswith("Briefing for "))
        self.assertIn("Calendar: not available", text)
        self.assertIn("not available - the forecast service did not answer", text)
        ledger = Ledger.from_env()
        assert ledger is not None
        records = ledger.read_between(
            STREAM_DELIVERIES, NOW - timedelta(days=400), NOW + timedelta(days=400)
        )
        (briefing_record,) = [record for record in records if record["kind"] == "briefing"]
        self.assertEqual(briefing_record["text"], text)
        self.assertEqual(briefing_record["marker"], "deliver_degraded")
        runs = ledger.read_between(
            STREAM_ACTIVITY, NOW - timedelta(days=400), NOW + timedelta(days=400)
        )
        self.assertEqual(
            [(run["job"], run["source"]) for run in runs if run["kind"] == "job_run"],
            [(WATCHER_JOB, "cron"), (BRIEFING_JOB, "cron")],
        )
        # No chat turn was recorded for the cron runs.
        self.assertEqual([run for run in runs if run["kind"] == "turn"], [])


# --- Kill and restore (carried M5 rows 10, 15 and 99) --------------------------------------


class MemoryBucket:
    """Test double of the bucket: create-only objects in memory, shared by the containers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.objects: dict[str, bytes] = {}

    def put(self, name: str, data: bytes, *, create_only: bool = False) -> None:
        with self._lock:
            if create_only and name in self.objects:
                raise PreconditionFailed("upload: the object already exists")
            self.objects[name] = bytes(data)

    def get(self, name: str) -> bytes:
        with self._lock:
            if name not in self.objects:
                raise ObjectNotFound("download: object not found")
            return self.objects[name]

    def list(self, prefix: str) -> list[ObjectInfo]:
        with self._lock:
            return [
                ObjectInfo(name, len(data), "1", "2026-11-16T00:00:00Z")
                for name, data in sorted(self.objects.items())
                if name.startswith(prefix)
            ]

    def delete(self, name: str) -> None:
        with self._lock:
            self.objects.pop(name, None)

    def exists(self, name: str) -> bool:
        with self._lock:
            return name in self.objects


class Killed(BaseException):
    """The process died at a stage of the run (a test double of a kill)."""


@dataclass
class Container:
    """One container lifetime: its own runtime directory and marker service, the shared
    bucket, and the real marker client."""

    runtime: Path
    service: MarkerService
    stopped: bool = False
    texts: list[str] = field(default_factory=list)

    def markers(self, timeout: float) -> MarkerClient:
        return MarkerClient(self.runtime, timeout=timeout)

    def stop(self) -> None:
        if not self.stopped:
            self.stopped = True
            self.service.stop()


class ServiceCase(JobCase):
    """Runs over the real M5 marker service and client, one container lifetime at a time,
    in front of the shared in-memory bucket double."""

    def setUp(self) -> None:
        super().setUp()
        self.bucket = MemoryBucket()
        base = "/tmp" if os.path.isdir("/tmp") else None
        self.short = Path(tempfile.mkdtemp(prefix="a3k", dir=base))
        self.addCleanup(shutil.rmtree, self.short, True)
        self.boots = 0

    def container(self) -> Container:
        self.boots += 1
        runtime = self.short / f"rt{self.boots}"
        store = MarkerStore(self.bucket, "state", lambda: 0.0, f"boot-{self.boots}")
        service = MarkerService(runtime / "a3-state.sock", store)
        self.assertTrue(service.start())
        box = Container(runtime, service)
        self.addCleanup(box.stop)
        return box

    def run_in(
        self, box: Container, job: str, when: datetime, kill_at: str = "", **execution: Any
    ) -> str | None:
        """One run of ``job`` at ``when`` in ``box``; None when it was killed at a stage."""

        def checkpoint(stage: str) -> None:
            if stage == kill_at:
                raise Killed(stage)

        self.clock.now = when
        deps = self.deps(markers=box.markers, checkpoint=checkpoint)
        try:
            return run_job(Execution(job, **execution), deps).text
        except Killed:
            return None

    def peek(self, box: Container, job: str, slot: str) -> object:
        reply = box.markers(5.0).request({"op": "peek", "job": job, "slot": slot})
        return None if reply is None else reply.get("status")


class KillRestoreTests(ServiceCase):
    def attempt(self, box: Container, day: int, kill_at: str = "") -> str | None:
        def checkpoint(stage: str) -> None:
            if stage == kill_at:
                raise Killed(stage)

        self.clock.now = local(day, 8, 0)
        execution = Execution(BRIEFING_JOB, execution_id=f"day{day}b{self.boots}")
        deps = self.deps(markers=box.markers, checkpoint=checkpoint)
        try:
            text = run_job(execution, deps).text
        except Killed:
            return None
        if text != SILENT_REPLY:
            box.texts.append(text)
        return text

    def test_ten_kill_and_restore_trials_give_no_duplicate(self) -> None:
        plan = [
            "claimed",
            "claimed",
            "claimed",
            "rendered",
            "rendered",
            "rendered",
            "recorded",
            "confirmed",
            "confirmed",
            "",
        ]
        delivered: dict[int, list[str]] = {}
        catch_ups = 0
        for trial, kill_at in enumerate(plan):
            day = 1 + trial
            first = self.container()
            outcome = self.attempt(first, day, kill_at)
            first.stop()
            # Restore: a new container (new boot, new runtime directory), the same bucket.
            second = self.container()
            again = self.attempt(second, day)
            # And one more run of the same slot in the restored container.
            third = self.attempt(second, day)
            second.stop()
            texts = [text for text in (outcome, again, third) if text and text != SILENT_REPLY]
            delivered[day] = texts
            with self.subTest(trial=trial, kill_at=kill_at):
                self.assertLessEqual(len(texts), 1, texts)
                self.assertEqual(third, SILENT_REPLY)
                if kill_at in ("claimed", "rendered", "recorded"):
                    # Killed between the claim and the hand-off: one catch-up delivery.
                    assert again is not None
                    self.assertTrue(again.startswith(CATCH_UP_PREFIX))
                    catch_ups += 1
                elif kill_at == "confirmed":
                    # Killed after the confirmation: skipped (the at-most-once window).
                    self.assertEqual(again, SILENT_REPLY)
                else:
                    assert outcome is not None
                    self.assertFalse(outcome.startswith(CATCH_UP_PREFIX))
                    self.assertEqual(again, SILENT_REPLY)
        duplicates = sum(max(0, len(texts) - 1) for texts in delivered.values())
        self.assertEqual(duplicates, 0)
        self.assertEqual(catch_ups, 7)
        logged = [line for line in self.log_lines() if line.get("catchUp") is True]
        self.assertEqual(len(logged), 7)
        self.assertTrue(all(line["markerDecision"] == "deliver" for line in logged))
        records = self.ledger.read_between(STREAM_DELIVERIES, local(1, 0), local(12, 0))
        self.assertEqual(sum(1 for record in records if record.get("catch_up") is True), 7)


# --- Findings of the final M6 review ---------------------------------------------------------


def synthetic_secret(length: int = 67) -> str:
    """A made-up secret value, built at run time so that no key-shaped text is committed."""
    return "probe-" + "".join(chr(ord("a") + (index * 7) % 26) for index in range(length - 6))


def windows(value: str, width: int = 8) -> list[str]:
    """Every piece of ``value`` that the guard would still call a secret (8 characters)."""
    return [value[index : index + width] for index in range(len(value) - width + 1)]


# The silence rule of Hermes v0.22.7 for cron replies (gateway/response_filters.py
# ``is_autonomous_silence_response``), written out here so the test does not depend on the
# code it checks: the whole reply, its first or its last line is a marker once stray edge
# punctuation is taken off, or the reply opens with a bracketed marker.
MARKERS = {"[SILENT]", "SILENT", "NO_REPLY", "NO REPLY"}


def _bare(line: str) -> str:
    text = line.strip()
    while text and not text[0].isalnum() and text[0] not in "[]":
        text = text[1:]
    while text and not text[-1].isalnum() and text[-1] not in "[]":
        text = text[:-1]
    return " ".join(text.upper().split())


def hermes_drops(reply: str) -> bool:
    stripped = reply.strip()
    if not stripped:
        return False
    lines = [line for line in stripped.splitlines() if line.strip()]
    if stripped.upper().startswith("[SILENT]"):
        return True
    return any(
        len(candidate.strip()) <= 64
        and (" ".join(candidate.strip().upper().split()) in MARKERS or _bare(candidate) in MARKERS)
        for candidate in (stripped, lines[0], lines[-1])
    )


class ApprovalsTests(JobCase):
    """T-PRO-02 (security F1, coverage F1, hermes F7): the recap lists the send approvals
    that wait in state, and a failed read never claims that a broker did not answer."""

    def recap(self) -> str:
        self.clock.now = local(16, 18, 0)
        return self.run_job(RECAP_JOB, scheduled_instant="2026-11-16T18:00:00-08:00").text

    def awaiting(self, text: str) -> str:
        """The approvals part of the "Awaiting you" line."""
        (line,) = [line for line in text.splitlines() if "Awaiting you" in line]
        return line.partition(", ")[2]

    def test_the_recap_counts_the_pending_send_approvals(self) -> None:
        self.sources.approvals = 2
        self.assertIn("2 send approvals pending", self.awaiting(self.recap()))
        self.assertIn("read:approvals", self.log)

    def test_a_failed_read_is_named_and_never_said_to_be_unanswered(self) -> None:
        self.sources.failing["approvals"] = "the send broker could not be reached"
        line = self.awaiting(self.recap())
        self.assertIn(
            "send approvals not available - the list of send approvals could not be read "
            "(the send broker could not be reached)",
            line,
        )
        self.assertNotIn("did not answer", line)
        # No reader at all: named as not read, again without "did not answer".
        self.sources.failing.clear()
        line = self.awaiting(self.recap())
        self.assertIn(proactive.APPROVALS_NOT_READ, line)
        self.assertNotIn("did not answer", line)

    def test_live_sources_count_through_the_reader_they_are_given(self) -> None:
        sources = LiveSources({}, ZONE, approvals=lambda: 3)
        self.assertEqual(sources.pending_approvals(), 3)

        def unreachable() -> int:
            raise UpstreamError("broker_unavailable", "The send broker could not be reached.")

        with self.assertRaises(SourceError) as caught:
            LiveSources({}, ZONE, approvals=unreachable).pending_approvals()
        self.assertEqual(caught.exception.part, "approvals")
        self.assertIn("could not be reached", caught.exception.reason)
        for bad in (-1, True, "2"):

            def reader(value: object = bad) -> int:
                return cast(int, value)

            with self.subTest(answer=bad), self.assertRaises(SourceError):
                LiveSources({}, ZONE, approvals=reader).pending_approvals()
        with self.assertRaises(SourceError) as caught:
            LiveSources({}, ZONE).pending_approvals()
        self.assertEqual(caught.exception.reason, proactive.APPROVALS_NOT_READ)


class RedactionTests(JobCase):
    """Security F2 and F3: a secret is redacted before any renderer cuts external text, and
    the stored watcher records hold no secret either."""

    def assert_no_piece(self, secret: str, *texts: str) -> None:
        for text in texts:
            found = [piece for piece in windows(secret) if piece in text]
            self.assertEqual(found, [], "a piece of the secret is left")

    def test_a_secret_cut_by_the_briefing_is_still_redacted(self) -> None:
        secret = synthetic_secret()
        self.env["A3_SAMPLE_API_KEY"] = secret
        subject = "Your new account details " + "x" * 15 + secret
        self.sources.mail_by_query[proactive.BRIEFING_MAIL_QUERY] = [
            message("s1", "Lab Desk <desk@example.org>", subject, "Key: " + secret)
        ]
        outcome = self.run_job(BRIEFING_JOB)
        self.assertIn("[redacted]", outcome.text)
        self.assert_no_piece(secret, outcome.text, json.dumps(self.deliveries()))

    def test_a_secret_cut_by_a_watcher_line_is_still_redacted(self) -> None:
        secret = synthetic_secret()
        self.env["A3_SAMPLE_API_KEY"] = secret
        title = "Planning call " + "y" * 66 + secret
        self.sources.events_list = [event("s2", title, NOW + timedelta(minutes=10))]
        unread = [
            message("u1", "Ops <ops@example.org>", "Urgent: " + "z" * 72 + secret, "x", urgent=True)
        ]
        self.sources.mail_by_query = {proactive.WATCHER_MAIL_QUERY: unread}
        outcome = self.run_job(WATCHER_JOB)
        self.assert_no_piece(secret, outcome.text, json.dumps(self.deliveries()))

    def test_every_stored_watcher_field_and_the_ledger_tool_hold_no_secret(self) -> None:
        # A value with the marks that telegram_plain changes: redaction must come first, or
        # the changed value would no longer match it (and be stored in pieces).
        secret = "abc*def](ghi-" + synthetic_secret(30)
        self.env["A3_SAMPLE_TOKEN"] = secret
        self.sources.events_list = [
            event("n1", f"Sync on {secret}", NOW + timedelta(minutes=15)),
            event("f1", f"Review of {secret}", NOW + timedelta(hours=6)),
        ]
        self.sources.mail_by_query = {
            proactive.WATCHER_MAIL_QUERY: [
                message("u2", "Ops <ops@example.org>", f"Urgent {secret}", "x", urgent=True)
            ]
        }
        outcome = self.run_job(WATCHER_JOB)
        plain = telegram_plain(secret)
        self.assertNotEqual(plain, secret)
        records = [record for record in self.deliveries() if record["kind"] != "delivery"]
        self.assertEqual(
            sorted(str(record["kind"]) for record in records), ["alert", "alert", "new_event"]
        )
        stored = json.dumps(records)
        self.assertIn("[redacted]", outcome.text)
        self.assert_no_piece(secret, outcome.text, stored)
        self.assert_no_piece(plain, outcome.text, stored)
        ledger_tools.configure(lambda: self.ledger)
        self.addCleanup(ledger_tools.configure, None)
        answer = ledger_tools.alert_ledger({"date": "2026-11-16"})
        self.assert_no_piece(secret, answer)
        self.assert_no_piece(plain, answer)


class FinalRedactionTests(JobCase):
    """Security F3: the second layer, the redaction of every shown and stored watcher text
    (alert text and title, new-event text and title) and its order before the Telegram
    clean-up. The reads are redacted first (``RedactionTests``); these tests hand the
    watcher texts that did not come through a read, so only this layer can catch them."""

    def setUp(self) -> None:
        super().setUp()
        self.secret = "abc*def](ghi-" + synthetic_secret(30)
        self.env["A3_SAMPLE_TOKEN"] = self.secret
        self.poll_run = proactive._Run(Execution(WATCHER_JOB), self.deps())

    def assert_redacted(self, *texts: str) -> None:
        for text in texts:
            self.assertIn("[redacted]", text)
            for value in (self.secret, telegram_plain(self.secret)):
                self.assertEqual([piece for piece in windows(value) if piece in text], [])

    def test_the_plain_text_is_redacted_before_it_is_made_telegram_plain(self) -> None:
        self.assert_redacted(self.poll_run.plain(f"Key {self.secret} end"))

    def test_alerts_and_new_events_are_redacted_as_they_are_shown_and_stored(self) -> None:
        alert = watcher.Alert(
            "urgent_mail",
            "mail-m1",
            f"Title {self.secret}",
            None,
            f"Urgent mail: {self.secret}",
            (f"Related mail: {self.secret}",),
            f"Offer {self.secret}",
        )
        new = watcher.NewEvent(
            "e1|2026-11-16T20:00:00Z",
            f"Review {self.secret}",
            NOW + timedelta(hours=4),
            f"Mon Nov 16 12:00-12:30: {self.secret}",
        )
        result = watcher.PollResult([alert], [new], {}, True)
        items = proactive._claim_items(self.poll_run, result, [])
        self.assertEqual([item.kind for item in items], ["alert", "new_event"])
        for item in items:
            self.assert_redacted(item.text, str(item.fields["title"]))
        shown = items[0].alert
        assert shown is not None
        self.assert_redacted(shown.offer, *shown.context)


class SilenceTests(JobCase):
    """Security F5: no delivered text can read as a Hermes silence marker."""

    def test_a_headline_without_a_source_never_ends_the_briefing_as_a_marker(self) -> None:
        self.env["A3_BRIEFING_NEWS"] = "on"
        for title in ("[SILENT]", "(NO_REPLY)", "no reply"):
            with self.subTest(title=title):
                self.sources.news_list = [NewsItem(title, "", "https://news.example.org/a")]
                text = self.run_job(BRIEFING_JOB, execution_id=f"n-{len(title)}").text
                self.assertFalse(hermes_drops(text), text.splitlines()[-1])

    def test_the_guard_closes_any_text_whose_last_line_reads_as_a_marker(self) -> None:
        for text in ("Watcher update\n- x\n[SILENT]", "Briefing\n  NO_REPLY."):
            with self.subTest(text=text):
                self.assertTrue(hermes_drops(text))
                safe = proactive.silence_safe(text, 1500)
                self.assertFalse(hermes_drops(safe))
                self.assertTrue(safe.startswith(text))
        self.assertEqual(proactive.silence_safe("Briefing\n- fine", 1500), "Briefing\n- fine")
        self.assertLessEqual(len(proactive.silence_safe("A\n" + "b" * 1600 + "\nSILENT", 100)), 100)


class OverflowTests(JobCase):
    """Security F6: an alert that the message only counts is not recorded as shown."""

    def test_alerts_left_out_of_the_message_are_flagged_in_the_ledger(self) -> None:
        unread = [
            message(
                f"o{index}",
                "Dean Office <office@example.net>",
                f"Urgent item {index}: " + "w" * 90,
                "Today.",
                urgent=True,
            )
            for index in range(14)
        ]
        self.sources.events_list = []
        self.sources.mail_by_query = {proactive.WATCHER_MAIL_QUERY: unread}
        outcome = self.run_job(WATCHER_JOB)
        self.assertIn("alerts not shown here", outcome.text)
        lines = set(outcome.text.splitlines())
        alerts = [record for record in self.deliveries() if record["kind"] == "alert"]
        self.assertEqual(len(alerts), 14)
        hidden = [record for record in alerts if record.get("shown") is False]
        self.assertTrue(hidden)
        for record in alerts:
            with self.subTest(record=record["event_key"]):
                self.assertEqual(f"- {record['text']}" in lines, record.get("shown") is True)
        ledger_tools.configure(lambda: self.ledger)
        self.addCleanup(ledger_tools.configure, None)
        answer = json.loads(ledger_tools.alert_ledger({"date": "2026-11-16"}))
        flags = {entry["id"]: entry["shown_in_message"] for entry in answer["entries"]}
        for record in alerts:
            self.assertEqual(flags[record["id"]], record.get("shown") is True)


class RecapDayTests(JobCase):
    """Security F8: a recap scheduled before midnight that starts after it describes the
    day of its scheduled instant."""

    def test_a_late_start_after_midnight_is_still_the_recap_of_the_scheduled_day(self) -> None:
        self.env["A3_RECAP_TIME"] = "23:55"
        self.clock.now = local(16, 8, 0)
        self.ledger.append(
            STREAM_DELIVERIES,
            {
                "kind": "briefing",
                "job": BRIEFING_JOB,
                "trigger": "schedule",
                "execution_id": "b-mon",
                "trigger_time": local(16, 8),
                "text": "Briefing for Monday",
            },
        )
        self.clock.now = local(17, 0, 0) + timedelta(seconds=40)
        text = self.run_job(RECAP_JOB, scheduled_instant="2026-11-16T23:55:00-08:00").text
        self.assertTrue(text.startswith("Recap for Monday 2026-11-16"), text.splitlines()[0])
        (proactive_line,) = [line for line in text.splitlines() if "Proactive" in line]
        self.assertNotIn("no briefing", proactive_line)
        self.assertIn("Tomorrow, Tuesday 2026-11-17", text)
        records = self.ledger.read_between(STREAM_DELIVERIES, local(16, 0), local(18, 0))
        (stored,) = [record for record in records if record["kind"] == "recap"]
        self.assertEqual(stored["trigger_time"], "2026-11-17T07:55:00Z")
        self.assertEqual(stored["text"], text)


class TelegramMarkTests(unittest.TestCase):
    """Security F9 and hermes F6: an asterisk keeps its look and loses its markup."""

    ITALIC = re.compile(r"\*([^*\n]+)\*")
    BOLD = re.compile(r"\*\*(.+?)\*\*")

    def test_an_asterisk_reads_the_same_and_no_pair_is_left(self) -> None:
        for text in ("Budget 5*3 = 15 units", "Q3 *final* numbers", "Rated 4*", "**bold**"):
            with self.subTest(text=text):
                plain = telegram_plain(text)
                self.assertNotIn("+", plain)
                self.assertNotIn("*", plain)
                self.assertIsNone(self.ITALIC.search(plain))
                self.assertIsNone(self.BOLD.search(plain))
                self.assertEqual(plain.replace(chr(0x2217), "*"), text)
                self.assertEqual(telegram_plain(plain), plain)


class BudgetSaveTests(JobCase):
    """Hermes F4: a watcher run past its budget saves no state, so its alerts come again."""

    def test_no_state_is_saved_once_the_budget_is_gone(self) -> None:
        self.sources.events_list = [event("b1", "Kelp survey sync", NOW + timedelta(minutes=20))]
        self.sources.mail_by_query = {}

        def late(stage: str) -> None:
            if stage == "recorded":
                self.monotonic.value += 100.0

        with mock.patch.object(proactive, "save_watcher_state") as save:
            first = run_job(Execution(WATCHER_JOB, execution_id="w1"), self.deps(checkpoint=late))
        save.assert_not_called()
        self.assertIn("Kelp survey sync", first.text)
        self.assertNotIn("confirm:", " ".join(self.log))
        self.assertFalse((self.data / proactive.WATCHER_STATE_FILE).exists())
        # The next run has its own budget and finds the alert again.
        again = run_job(Execution(WATCHER_JOB, execution_id="w2"), self.deps())
        self.assertIn("Kelp survey sync", again.text)


class SaveStateTests(unittest.TestCase):
    """Exactly-once F5: a short write never replaces the stored watcher state."""

    def test_a_short_write_keeps_the_previous_state(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / proactive.WATCHER_STATE_FILE
            first = watcher.poll(
                None, watcher.WatcherInput([], [], [], None), NOW, watcher.WatcherConfig(ZONE)
            ).state
            self.assertTrue(proactive.save_watcher_state(path, first))
            before = path.read_bytes()
            second = watcher.poll(
                None,
                watcher.WatcherInput(
                    [event("x1", "Tide walk", NOW + timedelta(hours=3))], [], [], None
                ),
                NOW,
                watcher.WatcherConfig(ZONE),
            ).state
            real_write = os.write

            def half(fd: int, data: bytes) -> int:
                return real_write(fd, bytes(data)[: max(1, len(data) // 2)])

            with mock.patch("os.write", side_effect=half):
                with self.assertLogs("a3_assistant.proactive", "WARNING"):
                    self.assertFalse(proactive.save_watcher_state(path, second))
            self.assertEqual(path.read_bytes(), before)
            self.assertIsNotNone(proactive.load_watcher_state(path))
            self.assertEqual(sorted(Path(folder).iterdir()), [path])


class WatcherMarkerTests(JobCase):
    """Coverage F2: the watcher's own marker decisions. A done slot is never delivered
    again; a claim without a done marker is delivered once as a catch-up."""

    def lead_slot(self, item: Event) -> str:
        key = f"{item.event_id}|{item.start.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}"
        return event_slot(proactive.alert_slot_id("catch_up", key))

    def test_a_done_alert_or_new_event_slot_is_left_out(self) -> None:
        soon = event("k1", "Kelp survey sync", NOW + timedelta(minutes=20))
        far = event("g1", "Grant planning", NOW + timedelta(hours=5))
        self.sources.events_list = [soon, far]
        self.sources.mail_by_query = {}
        far_key = f"g1|{far.start.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}"
        self.markers.answers[self.lead_slot(soon)] = Answer("skip", "exists_done")
        self.markers.answers[event_slot(f"alert|new_event|{far_key}")] = Answer(
            "skip", "exists_done"
        )
        outcome = self.run_job(WATCHER_JOB)
        self.assertEqual(outcome.text, SILENT_REPLY)
        self.assertEqual(self.deliveries(), [])
        self.assertNotIn("confirm:", " ".join(self.log))
        # The state still remembers both, so the next poll asks for neither again.
        self.log.clear()
        self.assertEqual(self.run_job(WATCHER_JOB, execution_id="again").text, SILENT_REPLY)
        self.assertEqual([entry for entry in self.log if entry.startswith("claim:")], [])

    def test_an_unconfirmed_alert_slot_is_delivered_once_as_a_catch_up(self) -> None:
        soon = event("k2", "Kelp survey sync", NOW + timedelta(minutes=20))
        self.sources.events_list = [soon]
        self.sources.mail_by_query = {}
        self.markers.answers[self.lead_slot(soon)] = Answer("deliver", "exists_unconfirmed")
        outcome = self.run_job(WATCHER_JOB)
        (line,) = [
            line
            for line in outcome.text.splitlines()
            if line.startswith("- ") and "Kelp survey sync" in line
        ]
        self.assertTrue(line.startswith(f"- {CATCH_UP_PREFIX}"), line)
        (record,) = [record for record in self.deliveries() if record["kind"] == "alert"]
        self.assertIs(record["catch_up"], True)
        self.assertIs(self.log_lines()[-1]["catchUp"], True)
        self.assertIn(f"confirm:{WATCHER_JOB}:{self.lead_slot(soon)}", self.log)


class LiveWeatherTests(unittest.TestCase):
    """Coverage F6: the forecast carries the day's highest wind, so the profile's wind rule
    can fire in the briefing."""

    def setUp(self) -> None:
        self.addCleanup(weather_tools.set_transport, urllib_transport)

    def test_the_wind_reaches_the_briefing(self) -> None:
        def transport(
            method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
        ) -> HttpResponse:
            if "geocoding" in url:
                data: dict[str, Any] = {
                    "results": [{"name": "Los Angeles", "latitude": 34.05, "longitude": -118.24}]
                }
            else:
                data = {
                    "daily_units": {"windspeed_10m_max": "km/h"},
                    "daily": {
                        "time": ["2026-11-16", "2026-11-17"],
                        "temperature_2m_max": [19.0, 18.0],
                        "temperature_2m_min": [9.0, 10.0],
                        "precipitation_probability_max": [10, 60],
                        "weathercode": [2, 61],
                        "windspeed_10m_max": [42.0, 10.0],
                    },
                }
            return HttpResponse(200, json.dumps(data).encode("ascii"))

        weather_tools.set_transport(transport)
        forecast = LiveSources({}, ZONE).forecast("Los Angeles", 2)
        self.assertEqual(forecast.days[0].wind_max_kmh, 42.0)
        self.assertEqual(forecast.days[1].wind_max_kmh, 10.0)
        text = briefing.render_briefing(
            briefing.BriefingInputs(events=[], mail=[], forecast=forecast),
            NOW,
            briefing.BriefingConfig.from_env({"A3_TIMEZONE": "America/Los_Angeles"}),
        )
        self.assertIn("wind up to 42 km/h", text)


class PluginApprovalsTests(PluginEntryTests):
    """T-PRO-02 through the real plugin entry point: the recap asks the send module."""

    def test_the_recap_reads_the_approvals_through_the_send_module(self) -> None:
        self.ctx.execution = Execution(RECAP_JOB, execution_id="r1")
        (block,) = [r for r in self.ctx.fire_pre_llm_call("cron", "cron_r1") if isinstance(r, dict)]
        (line,) = [line for line in block["message"].splitlines() if "Awaiting you" in line]
        approvals = line.partition("send approvals")[2]
        self.assertIn("could not be read (no send broker is configured)", approvals)
        self.assertNotIn("did not answer", approvals)


class WatcherRestoreTests(ServiceCase):
    """Exactly-once F1 and hermes F2: a lost or restored watcher state never alerts a
    meeting twice; the two lead alerts of an event share one marker slot."""

    def setUp(self) -> None:
        super().setUp()
        self.sources.events_list = [event("kelp-9", "Kelp survey sync", local(16, 10, 30))]
        self.sources.mail_by_query = {}
        self.state = self.data / proactive.WATCHER_STATE_FILE

    def lead_lines(self, text: str | None) -> list[str]:
        return [
            line
            for line in (text or "").splitlines()
            if line.startswith("- ") and "Kelp survey sync" in line and " at " in line
        ]

    def alerts(self) -> list[dict[str, object]]:
        records = self.ledger.read_between(STREAM_DELIVERIES, local(16, 0), local(17, 0))
        return [record for record in records if record["kind"] == "alert"]

    def test_a_lost_state_after_the_alert_gives_no_second_alert(self) -> None:
        first = self.container()
        self.run_in(first, WATCHER_JOB, local(16, 9, 50), execution_id="e1")
        sent = self.run_in(first, WATCHER_JOB, local(16, 10, 0), execution_id="e2")
        self.assertEqual(len(self.lead_lines(sent)), 1)
        first.stop()
        self.state.unlink()
        second = self.container()
        again = self.run_in(second, WATCHER_JOB, local(16, 10, 5), execution_id="e3")
        self.assertEqual(again, SILENT_REPLY)
        self.assertEqual(len(self.alerts()), 1)

    def test_a_state_restored_from_before_the_alert_gives_no_second_alert(self) -> None:
        first = self.container()
        self.run_in(first, WATCHER_JOB, local(16, 9, 50), execution_id="e1")
        saved = self.state.read_bytes()
        self.assertEqual(len(self.lead_lines(self.run_in(first, WATCHER_JOB, local(16, 10, 0)))), 1)
        first.stop()
        second = self.container()
        for when, name in ((local(16, 10, 5), "e3"), (local(16, 10, 35), "e4")):
            with self.subTest(when=when.isoformat()):
                self.state.write_bytes(saved)
                text = self.run_in(second, WATCHER_JOB, when, execution_id=name)
                self.assertEqual(text, SILENT_REPLY)
        self.assertEqual(len(self.alerts()), 1)

    def test_a_moved_meeting_still_alerts(self) -> None:
        box = self.container()
        self.run_in(box, WATCHER_JOB, local(16, 9, 50), execution_id="e1")
        self.assertEqual(len(self.lead_lines(self.run_in(box, WATCHER_JOB, local(16, 10, 0)))), 1)
        self.sources.events_list = [event("kelp-9", "Kelp survey sync", local(16, 10, 40))]
        moved = self.run_in(box, WATCHER_JOB, local(16, 10, 15), execution_id="e3")
        self.assertEqual(len(self.lead_lines(moved)), 1)
        self.assertIn("10:40-11:10", moved or "")


class WatcherKillRestoreTests(ServiceCase):
    """Coverage F2 (the carried M5 rows 10, 15 and 99 for the watcher) and coverage F11: a
    poll killed at each stage, then a new container with the state file saved before that
    poll, gives at most one delivery per alert, a catch-up for a kill before the hand-over,
    and one entry in the ledger tools and the recap."""

    def test_kills_at_each_stage_give_at_most_one_delivery_per_alert(self) -> None:
        stages = ("claimed", "rendered", "recorded", "confirmed")
        for day, kill_at in zip((16, 17, 18, 19), stages, strict=True):
            with self.subTest(kill_at=kill_at):
                self.sources.events_list = [
                    event(f"kelp-{day}", "Kelp survey sync", local(day, 10, 30))
                ]
                self.sources.mail_by_query = {}
                state = self.data / proactive.WATCHER_STATE_FILE
                first = self.container()
                self.run_in(first, WATCHER_JOB, local(day, 9, 50), execution_id=f"p{day}")
                saved = state.read_bytes()
                killed = self.run_in(
                    first, WATCHER_JOB, local(day, 10, 0), kill_at, execution_id=f"k{day}"
                )
                self.assertIsNone(killed)
                first.stop()
                state.write_bytes(saved)
                second = self.container()
                texts = [
                    self.run_in(second, WATCHER_JOB, local(day, minute // 60 + 10, minute % 60))
                    for minute in (5, 10)
                ]
                second.stop()
                sent = [
                    line
                    for text in texts
                    for line in (text or "").splitlines()
                    if line.startswith("- ") and " at " in line
                ]
                if kill_at == "confirmed":
                    # Killed after the done marker: the slot is not sent again.
                    self.assertEqual(sent, [])
                else:
                    self.assertEqual(len(sent), 1, sent)
                    self.assertTrue(sent[0].startswith(f"- {CATCH_UP_PREFIX}"), sent[0])
                    self.assertEqual(texts[1], SILENT_REPLY)
                ledger_tools.configure(lambda: self.ledger)
                self.addCleanup(ledger_tools.configure, None)
                answer = json.loads(
                    ledger_tools.alert_ledger({"date": f"2026-11-{day}", "kind": "alert"})
                )
                self.assertEqual(answer["count"], 1, answer["entries"])
                records = self.ledger.read_between(
                    STREAM_DELIVERIES, local(day, 0), local(day + 1, 0)
                )
                alerts = [record for record in records if record["kind"] == "alert"]
                if kill_at == "recorded":
                    # The killed poll's record is replaced by the catch-up's.
                    self.assertEqual(len(alerts), 2)
                    self.assertEqual(alerts[1]["supersedes"], alerts[0]["id"])


class BriefingSupersedeTests(ServiceCase):
    """Coverage F11: a briefing killed after its record and caught up later is counted
    once by the recap and by briefing_history."""

    def test_the_catch_up_replaces_the_record_of_the_killed_run(self) -> None:
        self.sources.events_list = []
        first = self.container()
        self.assertIsNone(
            self.run_in(first, BRIEFING_JOB, local(16, 8, 0), "recorded", execution_id="b1")
        )
        first.stop()
        second = self.container()
        again = self.run_in(second, BRIEFING_JOB, local(16, 8, 1), execution_id="b2")
        assert again is not None
        self.assertTrue(again.startswith(CATCH_UP_PREFIX))
        records = [record for record in self.deliveries() if record["kind"] == "briefing"]
        self.assertEqual(len(records), 2)
        self.assertEqual(records[1]["supersedes"], records[0]["id"])
        ledger_tools.configure(lambda: self.ledger)
        self.addCleanup(ledger_tools.configure, None)
        history = json.loads(
            ledger_tools.briefing_history({"kind": "briefing", "date": "2026-11-16"})
        )
        self.assertEqual(history["untrusted"]["text"], again)
        recap_text = self.run_in(
            second, RECAP_JOB, local(16, 18, 0), scheduled_instant="2026-11-16T18:00:00-08:00"
        )
        (line,) = [line for line in (recap_text or "").splitlines() if "Proactive" in line]
        # One entry, the catch-up ("briefing 08:01 scheduled, catch-up (pending)"), not the
        # record of the killed run beside it.
        self.assertEqual(line.count(" scheduled"), 1, line)
        self.assertIn("08:01 scheduled, catch-up", line)


class RunNowTakesTheDueSlotTests(ServiceCase):
    """Hermes F5: a run-now that Hermes lets replace a due scheduled occurrence also
    accounts for that day's slot, so a later fire of the slot skips."""

    def test_a_run_now_inside_the_grace_takes_the_unclaimed_slot(self) -> None:
        box = self.container()
        slot = daily_slot(local(16, 8, 0), "America/Los_Angeles", "08:00")
        self.assertEqual(self.peek(box, BRIEFING_JOB, slot), "unclaimed")
        text = self.run_in(
            box,
            BRIEFING_JOB,
            local(16, 8, 0) + timedelta(seconds=20),
            scheduled_instant=None,
            execution_id="now-1",
        )
        assert text is not None
        self.assertTrue(text.startswith("Briefing for"))
        self.assertEqual(self.peek(box, BRIEFING_JOB, slot), "exists_done")
        self.assertEqual(self.log_lines()[-1]["takenSlot"], slot)
        later = self.run_in(box, BRIEFING_JOB, local(16, 8, 1), execution_id="sched-1")
        self.assertEqual(later, SILENT_REPLY)

    def test_a_run_now_outside_the_grace_or_after_the_slot_ran_takes_nothing(self) -> None:
        box = self.container()
        slot = daily_slot(local(16, 8, 0), "America/Los_Angeles", "08:00")
        self.run_in(box, BRIEFING_JOB, local(16, 10, 30), scheduled_instant=None)
        self.assertEqual(self.peek(box, BRIEFING_JOB, slot), "unclaimed")
        self.assertEqual(self.log_lines()[-1]["takenSlot"], "")
        self.run_in(box, BRIEFING_JOB, local(17, 8, 0), execution_id="sched-2")
        tuesday = daily_slot(local(17, 8, 0), "America/Los_Angeles", "08:00")
        self.run_in(box, BRIEFING_JOB, local(17, 8, 5), scheduled_instant=None)
        self.assertEqual(self.log_lines()[-1]["takenSlot"], "")
        self.assertEqual(self.peek(box, BRIEFING_JOB, tuesday), "exists_done")


if __name__ == "__main__":
    unittest.main()
