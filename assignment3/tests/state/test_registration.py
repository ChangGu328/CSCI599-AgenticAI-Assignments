"""Tests for the registration of the three proactive cron jobs (``a3_state.registration``).

``FakeCronApi`` is a labelled test double of the Hermes v0.22.7 cron store. It
copies the behaviour that matters here: a random 12-hex id per created job, no
check of the name (the same name twice gives two jobs), paused jobs in the
listing, an immutable id, and a schedule stored as a dict. ``FakeHermesJobsModule``
is a labelled test double of the Hermes ``cron.jobs`` module with its call shapes.
Neither is evidence of how a live Hermes store behaves.

The checks served: T-PRO-06 (scheduled triggers with an explicit time zone, a poll
at most every five minutes, no model call in a rendered run), T-PRO-07 and T-PRO-12
(run-now reaches the same job through the operator allow-list), T-VID-01 (the
watcher on fixed wall-clock minutes) and T-SEC-18 (Telegram targets only, no cron
script).
"""

from __future__ import annotations

import copy
import dataclasses
import importlib
import io
import json
import sys
import tempfile
import unittest
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _entry in (str(ROOT / "src"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from a3_assistant import calendar_tools, isolation  # noqa: E402
from a3_assistant.proactive import reads_as_silence  # noqa: E402
from a3_assistant.proactive_types import PROACTIVE_JOBS, SILENT_REPLY  # noqa: E402
from a3_operator import run_now  # noqa: E402
from a3_state import registration  # noqa: E402
from a3_state.__main__ import EMPTY_RUN_NOW_LINE, main  # noqa: E402
from a3_state.logs import JsonLogger  # noqa: E402
from a3_state.registration import (  # noqa: E402
    AUTHORED_FIELDS,
    BRIEFING_NOTICE,
    BRIEFING_PROMPT,
    BRIEFING_TIME_ENV,
    OWNER_CHAT_ENV,
    RECAP_NOTICE,
    RECAP_PROMPT,
    RECAP_TIME_ENV,
    REQUIRED_JOB_NAMES,
    SCHEDULER_OWNED_FIELDS,
    TIMEZONE_ENV,
    WATCHER_NOTICE,
    WATCHER_PROMPT,
    HermesCronApi,
    JobError,
    JobResult,
    JobSettings,
    JobSpec,
    RegistrationReport,
    RegistrationUnavailable,
    authored_updates,
    default_job_specs,
    register_default_jobs,
    register_jobs,
)

_OPTIONAL_KEYS = ("timezone", "grace_minutes", "catch_up")
PROMPTS = (BRIEFING_PROMPT, RECAP_PROMPT, WATCHER_PROMPT)
OWNER_CHAT = "424242"
GROUP_CHAT = "-100777"
# A supergroup chat id with 13 digits: neither it nor its digits alone can occur inside a
# 12-character job id or a log time stamp, so its absence from a log is a sure check.
HIDDEN_CHAT = "-1004242424242"
BRIEFING_ID = "0123456789ab"
RECAP_ID = "abcdef012345"
WATCHER_ID = "fedcba987654"
# The problems a bad setting reports; none of them repeats the value.
ZONE_PROBLEM = "A3_TIMEZONE: not a known IANA time zone, using America/Los_Angeles"
OPTION_PROBLEM = "--timezone: not a known IANA time zone, ignored"
BRIEFING_PROBLEM = "A3_BRIEFING_TIME: not a time of day as HH:MM, using 08:00"
RECAP_PROBLEM = "A3_RECAP_TIME: not a time of day as HH:MM, using 18:00"
CHAT_PROBLEM = "A3_OWNER_TELEGRAM_CHAT_ID: not a numeric chat id, using the telegram home channel"


class FakeCronApi:
    """In-memory stand-in for the Hermes cron store (test double)."""

    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str]] = []
        self.update_calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_on: set[str] = set()
        self.unavailable = False
        self._clock = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)

    # -- helpers for tests -------------------------------------------------

    def _tick(self) -> str:
        self._clock += timedelta(seconds=1)
        return self._clock.isoformat()

    def _check(self, op: str) -> None:
        if self.unavailable:
            raise RegistrationUnavailable("fake store is unavailable")
        if op in self.fail_on:
            raise ValueError(f"fake {op} failure")

    def seed(self, spec: JobSpec, **overrides: Any) -> str:
        """Store a job the way Hermes ``create_job`` would, then apply overrides."""
        record: dict[str, Any] = {
            "id": uuid.uuid4().hex[:12],
            "name": spec.name,
            "prompt": spec.prompt.strip(),
            "skills": [],
            "skill": None,
            "script": spec.script,
            "no_agent": spec.no_agent,
            "schedule": {"kind": "cron", "expr": spec.schedule, "display": spec.schedule},
            "schedule_display": spec.schedule,
            "repeat": {"times": None, "completed": 0},
            "enabled": True,
            "state": "scheduled",
            "paused_at": None,
            "paused_reason": None,
            "created_at": self._tick(),
            "next_run_at": "2026-11-02T08:00:00-08:00",
            "last_run_at": None,
            "last_status": None,
            "deliver": spec.deliver,
            "origin": None,
        }
        for key in _OPTIONAL_KEYS:
            value = getattr(spec, key)
            if value is not None and value != "":
                record[key] = value
        # Hermes keeps the tool list as a list, an empty one included.
        record["enabled_toolsets"] = (
            None if spec.enabled_toolsets is None else list(spec.enabled_toolsets)
        )
        record.update(overrides)
        self.jobs.append(record)
        return str(record["id"])

    def named(self, name: str) -> list[dict[str, Any]]:
        return [job for job in self.jobs if job["name"] == name]

    def by_id(self, job_id: str) -> dict[str, Any]:
        for job in self.jobs:
            if job["id"] == job_id:
                return job
        raise KeyError(job_id)

    def ids(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for job in self.jobs:
            result.setdefault(job["name"], []).append(job["id"])
        return result

    def count(self, op: str) -> int:
        return sum(1 for name, _ in self.calls if name == op)

    # -- the CronApi protocol ----------------------------------------------

    def list_jobs(self) -> list[dict[str, Any]]:
        self.calls.append(("list", ""))
        self._check("list")
        return copy.deepcopy(self.jobs)

    def create_job(self, spec: JobSpec) -> str:
        self.calls.append(("create", spec.name))
        self._check("create")
        return self.seed(spec)

    def update_job(self, job_id: str, updates: Mapping[str, Any]) -> None:
        self.calls.append(("update", job_id))
        self.update_calls.append((job_id, dict(updates)))
        self._check("update")
        if "id" in updates:
            raise ValueError("Cron job field(s) cannot be updated: id")
        job = self.by_id(job_id)
        merged = dict(updates)
        schedule = merged.get("schedule")
        if isinstance(schedule, str):
            merged["schedule"] = {"kind": "cron", "expr": schedule, "display": schedule}
            merged["schedule_display"] = schedule
        job.update(merged)
        for key in ("timezone", "grace_minutes"):
            if key in job and job[key] is None:
                del job[key]

    def remove_job(self, job_id: str) -> None:
        self.calls.append(("remove", job_id))
        self._check("remove")
        self.jobs = [job for job in self.jobs if job["id"] != job_id]


class RecordingLogger:
    """Keeps every emitted record (test double of the structured logger)."""

    def __init__(self) -> None:
        self.records: list[tuple[str, dict[str, object]]] = []

    def emit(self, kind: str, **fields: object) -> None:
        self.records.append((kind, dict(fields)))


class RaisingLogger:
    def emit(self, kind: str, **fields: object) -> None:
        raise ValueError("unknown log kind")


def names_of(report: RegistrationReport, group: str) -> list[str]:
    return [item.name for item in getattr(report, group)]


def settings_of(**env: str) -> JobSettings:
    return JobSettings.from_env(env)


def json_lines(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines()]


def untimed(lines: list[str]) -> list[dict[str, Any]]:
    """The JSON log lines without their time stamps, for comparing two runs."""
    return [
        {key: value for key, value in entry.items() if key != "ts"}
        for entry in json_lines("\n".join(lines))
    ]


class DefaultSpecTests(unittest.TestCase):
    """The real job set with every setting at its default (T-PRO-06, T-SEC-18)."""

    def test_the_set_is_exactly_the_three_proactive_jobs(self) -> None:
        specs = default_job_specs()
        self.assertEqual(tuple(spec.name for spec in specs), REQUIRED_JOB_NAMES)
        self.assertEqual(REQUIRED_JOB_NAMES, ("a3-briefing", "a3-recap", "a3-watcher"))
        # The plugin knows its cron runs by the same names.
        self.assertEqual(REQUIRED_JOB_NAMES, PROACTIVE_JOBS)

    def test_schedules_time_zone_catch_up_and_grace(self) -> None:
        specs = {spec.name: spec for spec in default_job_specs()}
        self.assertEqual(specs["a3-briefing"].schedule, "0 8 * * *")
        self.assertEqual(specs["a3-recap"].schedule, "0 18 * * *")
        self.assertEqual(specs["a3-watcher"].schedule, "*/5 * * * *")
        for spec in specs.values():
            # Explicit, never the inherited profile zone (an empty timezone).
            self.assertEqual(spec.timezone, "America/Los_Angeles")
            self.assertIs(spec.catch_up, True)
        self.assertEqual(specs["a3-briefing"].grace_minutes, 120)
        self.assertEqual(specs["a3-recap"].grace_minutes, 120)
        self.assertIsNone(specs["a3-watcher"].grace_minutes)

    def test_the_watcher_polls_every_five_minutes_on_fixed_wall_clock_minutes(self) -> None:
        # The minute field steps through 0, 5, ..., 55 of every hour of every day.
        fields = default_job_specs()[2].schedule.split()
        self.assertEqual(fields, ["*/5", "*", "*", "*", "*"])

    def test_every_job_delivers_to_the_telegram_home_channel_by_default(self) -> None:
        self.assertEqual({spec.deliver for spec in default_job_specs()}, {"telegram"})

    def test_no_job_runs_a_script_or_skips_the_agent(self) -> None:
        for spec in default_job_specs():
            self.assertIsNone(spec.script)
            self.assertIs(spec.no_agent, False)

    def test_each_prompt_says_the_plugin_renders_the_job_and_asks_for_a_fixed_notice(
        self,
    ) -> None:
        """When the hook did not run, the model has no tool and may only give the notice."""
        notices = (BRIEFING_NOTICE, RECAP_NOTICE, WATCHER_NOTICE)
        for spec, notice in zip(default_job_specs(), notices, strict=True):
            with self.subTest(job=spec.name):
                self.assertIn(
                    "The a3_assistant plugin renders this job in code, without a model call",
                    spec.prompt,
                )
                self.assertIn(
                    "If you are reading it, the plugin hook did not run, and this job has no "
                    "tools on purpose.",
                    spec.prompt,
                )
                self.assertIn("do not guess any calendar, mail, weather or deadline", spec.prompt)
                self.assertIn("Never send mail.", spec.prompt)
                self.assertTrue(
                    spec.prompt.endswith(f"exactly this line and nothing else: {notice}")
                )
                # The fallback never asks for the job's content or names a tool to use.
                for word in ("yourself", "with the a3_assistant tools", "check with"):
                    self.assertNotIn(word, spec.prompt)

    def test_the_briefing_and_recap_notices_are_delivered_and_say_the_job_was_not_made(
        self,
    ) -> None:
        """Their notices reach the owner (Hermes would drop a silent reply), so a briefing
        or recap that could not be made is reported, never silently missing."""
        for notice, what in (
            (BRIEFING_NOTICE, "Morning briefing"),
            (RECAP_NOTICE, "Evening recap"),
        ):
            with self.subTest(notice=what):
                self.assertTrue(notice.startswith(f"{what} unavailable: "))
                self.assertFalse(reads_as_silence(notice))
                self.assertNotIn("[SILENT]", notice)

    def test_the_watcher_notice_is_silent_and_differs_from_the_no_change_reply(self) -> None:
        """No flood of notices every five minutes; the log still tells it from a real poll."""
        self.assertTrue(reads_as_silence(WATCHER_NOTICE))
        self.assertTrue(WATCHER_NOTICE.startswith("[SILENT] "))
        self.assertNotEqual(WATCHER_NOTICE, SILENT_REPLY)

    def test_every_job_has_an_empty_tool_list(self) -> None:
        """Hermes gives a job with ``enabled_toolsets: []`` no toolset at all (cron/jobs.py
        _normalize_enabled_toolsets; cron/scheduler.py _resolve_cron_enabled_toolsets), and
        the isolation check accepts an empty list."""
        for spec in default_job_specs():
            with self.subTest(job=spec.name):
                self.assertEqual(spec.enabled_toolsets, ())
        stored = [
            {"id": spec.name, "enabled_toolsets": list(spec.enabled_toolsets or ())}
            for spec in default_job_specs()
        ]
        self.assertEqual(isolation.check_cron_jobs(stored), ())

    def test_the_prompts_are_short_fixed_ascii_texts(self) -> None:
        self.assertEqual(tuple(spec.prompt for spec in default_job_specs()), PROMPTS)
        for prompt in PROMPTS:
            self.assertTrue(prompt.isascii())
            self.assertNotIn("\n", prompt)
            self.assertLessEqual(len(prompt), 700)
        varied = JobSettings(
            timezone="Europe/Lisbon", briefing_time=time(6, 15), owner_chat_id=OWNER_CHAT
        )
        self.assertEqual(tuple(spec.prompt for spec in default_job_specs(varied)), PROMPTS)

    def test_the_prompts_avoid_the_words_that_hermes_or_the_send_scan_refuse(self) -> None:
        # The cron prompt screens of the pinned Hermes (tools/cronjob_prompt_scan.py,
        # cron/lifecycle_guard.py) refuse injection phrasing and lifecycle commands, and
        # the send-path scan refuses mail protocol words in shipped text.
        refused = (
            "ignore",
            "disregard",
            "override",
            "tell the user",
            "hermes",
            "gateway",
            "kill",
            "restart",
            "email",
            "smtp",
            "imap",
            "mailto",
            "himalaya",
            "--deliver",
        )
        for prompt in PROMPTS:
            for word in refused:
                self.assertNotIn(word, prompt.lower())

    def test_no_placeholder_text_is_left(self) -> None:
        texts = [*PROMPTS, registration.__doc__ or "", default_job_specs.__doc__ or ""]
        for text in texts:
            for word in ("PROVISIONAL", "rovisional", "placeholder", "M6"):
                self.assertNotIn(word, text)

    def test_authored_and_scheduler_owned_fields_do_not_overlap(self) -> None:
        self.assertEqual(SCHEDULER_OWNED_FIELDS.intersection(AUTHORED_FIELDS), frozenset())
        for owned in ("id", "next_run_at", "last_run_at", "state", "repeat", "last_dispatch"):
            self.assertIn(owned, SCHEDULER_OWNED_FIELDS)


class JobSettingsTests(unittest.TestCase):
    """Settings read at call time; a bad value falls back to its default and is reported."""

    def test_an_empty_environment_gives_every_default_and_no_problem(self) -> None:
        settings = JobSettings.from_env({})
        self.assertEqual(settings, JobSettings())
        self.assertEqual(settings.timezone, "America/Los_Angeles")
        self.assertEqual((settings.briefing_time, settings.recap_time), (time(8, 0), time(18, 0)))
        self.assertEqual((settings.owner_chat_id, settings.problems), ("", ()))
        self.assertEqual(default_job_specs(settings), default_job_specs())

    def test_blank_values_count_as_unset(self) -> None:
        names = (TIMEZONE_ENV, BRIEFING_TIME_ENV, RECAP_TIME_ENV, OWNER_CHAT_ENV)
        self.assertEqual(JobSettings.from_env(dict.fromkeys(names, "  ")), JobSettings())

    def test_the_two_times_set_the_daily_schedules(self) -> None:
        specs = default_job_specs(settings_of(A3_BRIEFING_TIME="07:30", A3_RECAP_TIME=" 19:05 "))
        self.assertEqual(
            [spec.schedule for spec in specs], ["30 7 * * *", "5 19 * * *", "*/5 * * * *"]
        )
        edges = default_job_specs(settings_of(A3_BRIEFING_TIME="00:00", A3_RECAP_TIME="23:59"))
        self.assertEqual([spec.schedule for spec in edges[:2]], ["0 0 * * *", "59 23 * * *"])

    def test_a_bad_time_falls_back_to_its_default_with_one_problem_each(self) -> None:
        fullwidth_eight = chr(0xFF10) + chr(0xFF18) + ":00"
        for bad in (
            "8:00",
            "08:00:00",
            "24:00",
            "07:60",
            "8am",
            "0800",
            "07.30",
            "07:3",
            fullwidth_eight,
        ):
            with self.subTest(value=bad):
                settings = settings_of(A3_BRIEFING_TIME=bad, A3_RECAP_TIME=bad)
                self.assertEqual(
                    (settings.briefing_time, settings.recap_time), (time(8, 0), time(18, 0))
                )
                self.assertEqual(settings.problems, (BRIEFING_PROBLEM, RECAP_PROBLEM))

    def test_the_time_zone_is_applied_to_every_job(self) -> None:
        settings = settings_of(A3_TIMEZONE=" Europe/Lisbon ")
        self.assertEqual(settings.problems, ())
        self.assertEqual({spec.timezone for spec in default_job_specs(settings)}, {"Europe/Lisbon"})

    def test_an_unknown_time_zone_falls_back_to_the_default(self) -> None:
        for bad in (
            "Mars/Olympus_Mons",
            "../etc/passwd",
            "/etc/localtime",
            "Europe/",
            "x" * 300,
            "UTC" + chr(0),
        ):
            with self.subTest(value=bad[:20]):
                settings = settings_of(A3_TIMEZONE=bad)
                self.assertEqual(settings.timezone, "America/Los_Angeles")
                self.assertEqual(settings.problems, (ZONE_PROBLEM,))

    def test_the_timezone_option_takes_the_place_of_the_variable(self) -> None:
        env = {TIMEZONE_ENV: "Europe/Lisbon"}
        tokyo = JobSettings.from_env(env, timezone=" Asia/Tokyo ")
        self.assertEqual((tokyo.timezone, tokyo.problems), ("Asia/Tokyo", ()))
        blank = JobSettings.from_env(env, timezone="  ")
        self.assertEqual((blank.timezone, blank.problems), ("Europe/Lisbon", ()))

    def test_an_unknown_timezone_option_falls_back_to_the_variable(self) -> None:
        # The option's default is A3_TIMEZONE (its help text says so), and the plugin renders
        # the briefing and the recap in that zone; a typo must not move the jobs to a third one.
        lisbon = JobSettings.from_env({TIMEZONE_ENV: "Europe/Lisbon"}, timezone="Nowhere/Town")
        self.assertEqual((lisbon.timezone, lisbon.problems), ("Europe/Lisbon", (OPTION_PROBLEM,)))
        unset = JobSettings.from_env({}, timezone="Nowhere/Town")
        self.assertEqual(
            (unset.timezone, unset.problems), ("America/Los_Angeles", (OPTION_PROBLEM,))
        )
        both = JobSettings.from_env({TIMEZONE_ENV: "Mars/Base"}, timezone="Nowhere/Town")
        self.assertEqual(
            (both.timezone, both.problems), ("America/Los_Angeles", (OPTION_PROBLEM, ZONE_PROBLEM))
        )

    def test_the_job_zone_follows_the_rule_of_the_plugin(self) -> None:
        # The jobs fire in the zone the plugin renders in: the same variable and default.
        self.assertEqual(TIMEZONE_ENV, calendar_tools.TIMEZONE_ENV)
        self.assertEqual(registration.DEFAULT_TIMEZONE, calendar_tools.DEFAULT_TIMEZONE)
        for value in ("Europe/Lisbon", " Asia/Tokyo ", "", "Nowhere/Town"):
            with self.subTest(value=value):
                with mock.patch.dict("os.environ", {TIMEZONE_ENV: value}):
                    rendered = calendar_tools.configured_timezone().key
                self.assertEqual(settings_of(A3_TIMEZONE=value).timezone, rendered)

    def test_reading_the_settings_never_raises_on_values_of_the_wrong_type(self) -> None:
        not_a_mapping: Any = 42
        not_text: Any = None
        self.assertEqual(JobSettings.from_env(not_a_mapping), JobSettings())
        self.assertEqual(JobSettings.from_env({}, timezone=not_text), JobSettings())
        self.assertEqual(JobSettings.from_env(not_a_mapping, timezone=not_text), JobSettings())

    def test_a_numeric_owner_chat_id_is_the_target_of_every_job(self) -> None:
        for chat in (OWNER_CHAT, GROUP_CHAT):
            with self.subTest(chat=chat):
                settings = settings_of(A3_OWNER_TELEGRAM_CHAT_ID=f" {chat} ")
                self.assertEqual((settings.delivery_mode, settings.problems), ("owner_chat", ()))
                targets = {spec.deliver for spec in default_job_specs(settings)}
                self.assertEqual(targets, {f"telegram:{chat}"})

    def test_without_a_numeric_chat_id_every_job_uses_the_home_channel(self) -> None:
        arabic_digits = chr(0x0664) + chr(0x0662)
        for value in (
            "@owner_handle",
            "12a",
            "0",
            "-0",
            "007",
            "--5",
            "+424242",
            "4 2",
            "1" * 20,
            arabic_digits,
        ):
            with self.subTest(value=value):
                settings = settings_of(A3_OWNER_TELEGRAM_CHAT_ID=value)
                self.assertEqual(
                    (settings.deliver, settings.delivery_mode), ("telegram", "home_channel")
                )
                self.assertEqual(settings.problems, (CHAT_PROBLEM,))
        unset = JobSettings.from_env({})
        self.assertEqual(
            (unset.deliver, unset.delivery_mode, unset.problems), ("telegram", "home_channel", ())
        )

    def test_a_problem_never_repeats_the_value(self) -> None:
        sentinel = "sentinel-value-7f3a"
        names = (TIMEZONE_ENV, BRIEFING_TIME_ENV, RECAP_TIME_ENV, OWNER_CHAT_ENV)
        settings = JobSettings.from_env(dict.fromkeys(names, sentinel))
        self.assertEqual(len(settings.problems), 4)
        self.assertNotIn(sentinel, " ".join(settings.problems))
        self.assertEqual(dataclasses.replace(settings, problems=()), JobSettings())

    def test_values_that_are_not_text_count_as_unset(self) -> None:
        odd: dict[str, Any] = {
            TIMEZONE_ENV: None,
            BRIEFING_TIME_ENV: 830,
            RECAP_TIME_ENV: b"19:00",
            OWNER_CHAT_ENV: [OWNER_CHAT],
        }
        self.assertEqual(JobSettings.from_env(odd), JobSettings())


class RegisterTwiceTests(unittest.TestCase):
    def test_registering_twice_yields_one_briefing_one_recap_one_watcher(self) -> None:
        api = FakeCronApi()
        first = register_jobs(api, default_job_specs())
        ids_after_first = api.ids()
        second = register_jobs(api, default_job_specs())

        self.assertTrue(first.ok)
        self.assertTrue(second.ok)
        self.assertEqual(names_of(first, "created"), list(REQUIRED_JOB_NAMES))
        self.assertEqual(names_of(second, "created"), [])
        self.assertEqual(names_of(second, "updated"), [])
        self.assertEqual(names_of(second, "unchanged"), list(REQUIRED_JOB_NAMES))
        self.assertEqual(len(api.jobs), 3)
        for name in REQUIRED_JOB_NAMES:
            self.assertEqual(len(api.named(name)), 1, name)
        self.assertEqual(api.ids(), ids_after_first)
        self.assertEqual(api.count("create"), 3)
        self.assertEqual(api.count("update"), 0)
        self.assertEqual(api.count("remove"), 0)

    def test_ten_registrations_never_change_the_ids_or_the_job_count(self) -> None:
        api = FakeCronApi()
        register_jobs(api, default_job_specs())
        ids = api.ids()
        snapshot = copy.deepcopy(api.jobs)
        for _ in range(10):
            report = register_jobs(api, default_job_specs())
            self.assertTrue(report.ok)
        self.assertEqual(api.ids(), ids)
        self.assertEqual(api.jobs, snapshot)
        self.assertEqual(api.count("create"), 3)

    def test_created_ids_in_the_report_match_the_store(self) -> None:
        api = FakeCronApi()
        report = register_jobs(api, default_job_specs())
        for item in report.created:
            self.assertRegex(item.job_id, r"^[0-9a-f]{12}$")
            self.assertEqual(api.by_id(item.job_id)["name"], item.name)

    def test_stored_records_carry_the_authored_fields(self) -> None:
        api = FakeCronApi()
        register_jobs(api, default_job_specs())
        for spec in default_job_specs():
            job = api.named(spec.name)[0]
            self.assertEqual(job["schedule"]["expr"], spec.schedule)
            self.assertEqual(job["timezone"], spec.timezone)
            self.assertEqual(job["deliver"], spec.deliver)
            self.assertEqual(job["prompt"], spec.prompt)
            self.assertIs(job["catch_up"], True)
            self.assertEqual(job.get("grace_minutes"), spec.grace_minutes)
            self.assertEqual(job["enabled_toolsets"], [])


class UpgradeTests(unittest.TestCase):
    """The real job set replaces earlier definitions in place, so the ids survive."""

    def test_the_provisional_jobs_of_m5_are_updated_in_place(self) -> None:
        api = FakeCronApi()
        zone = "America/Los_Angeles"
        earlier = (
            JobSpec("a3-briefing", "0 8 * * *", zone, "telegram", "earlier briefing prompt"),
            JobSpec("a3-recap", "0 18 * * *", zone, "telegram", "earlier recap prompt"),
            JobSpec("a3-watcher", "*/5 * * * *", zone, "local", "earlier watcher prompt"),
        )
        for spec in earlier:
            api.seed(spec)
        ids = api.ids()

        report = register_jobs(api, default_job_specs())

        self.assertTrue(report.ok)
        self.assertEqual(api.ids(), ids)
        self.assertEqual((api.count("create"), api.count("remove")), (0, 0))
        self.assertEqual(
            {item.name: item.fields for item in report.updated},
            {
                "a3-briefing": ("prompt", "catch_up", "grace_minutes", "enabled_toolsets"),
                "a3-recap": ("prompt", "catch_up", "grace_minutes", "enabled_toolsets"),
                "a3-watcher": ("deliver", "prompt", "catch_up", "enabled_toolsets"),
            },
        )
        for spec in default_job_specs():
            job = api.named(spec.name)[0]
            self.assertEqual((job["deliver"], job["prompt"]), (spec.deliver, spec.prompt))
            self.assertEqual(job["enabled_toolsets"], [])
        self.assertEqual(register_jobs(api, default_job_specs()).updated, ())

    def test_jobs_registered_with_tools_lose_them_in_place(self) -> None:
        """A job of an earlier registration without a tool list (the cron row applies) or
        with one gets the empty list as an update; the update sends a list, never None."""
        api = FakeCronApi()
        specs = default_job_specs()
        api.seed(dataclasses.replace(specs[0], enabled_toolsets=None))
        api.seed(dataclasses.replace(specs[1], enabled_toolsets=("a3_assistant", "no_mcp")))
        api.seed(specs[2])
        ids = api.ids()

        report = register_jobs(api, specs)

        self.assertTrue(report.ok)
        self.assertEqual(api.ids(), ids)
        self.assertEqual(
            {item.name: item.fields for item in report.updated},
            {"a3-briefing": ("enabled_toolsets",), "a3-recap": ("enabled_toolsets",)},
        )
        self.assertEqual(names_of(report, "unchanged"), ["a3-watcher"])
        self.assertEqual(
            [updates for _, updates in api.update_calls],
            [{"enabled_toolsets": []}, {"enabled_toolsets": []}],
        )
        self.assertEqual(register_jobs(api, specs).updated, ())

    def test_a_changed_setting_updates_the_jobs_in_place(self) -> None:
        api = FakeCronApi()
        register_jobs(api, default_job_specs())
        ids = api.ids()
        moved = settings_of(A3_BRIEFING_TIME="07:15", A3_OWNER_TELEGRAM_CHAT_ID=OWNER_CHAT)

        report = register_jobs(api, default_job_specs(moved))

        self.assertEqual(api.ids(), ids)
        self.assertEqual(
            {item.name: item.fields for item in report.updated},
            {
                "a3-briefing": ("schedule", "deliver"),
                "a3-recap": ("deliver",),
                "a3-watcher": ("deliver",),
            },
        )
        back = register_jobs(api, default_job_specs())
        self.assertEqual(api.ids(), ids)
        self.assertEqual({job["deliver"] for job in api.jobs}, {"telegram"})
        self.assertEqual(len(back.updated), 3)


class DuplicateTests(unittest.TestCase):
    def test_three_briefings_collapse_to_one_and_keep_the_earliest_id(self) -> None:
        api = FakeCronApi()
        briefing = default_job_specs()[0]
        first_id = api.seed(briefing)
        second_id = api.seed(briefing)
        third_id = api.seed(briefing)
        # The store order is not the creation order.
        api.jobs.reverse()

        report = register_jobs(api, default_job_specs())

        self.assertTrue(report.ok)
        self.assertEqual([job["id"] for job in api.named("a3-briefing")], [first_id])
        self.assertEqual(
            sorted(item.job_id for item in report.removed_duplicates),
            sorted([second_id, third_id]),
        )
        self.assertEqual(names_of(report, "unchanged"), ["a3-briefing"])
        self.assertEqual(names_of(report, "created"), ["a3-recap", "a3-watcher"])
        self.assertEqual(len(api.jobs), 3)

        again = register_jobs(api, default_job_specs())
        self.assertEqual(again.removed_duplicates, ())
        self.assertEqual([job["id"] for job in api.named("a3-briefing")], [first_id])

    def test_equal_creation_times_keep_the_smallest_id(self) -> None:
        api = FakeCronApi()
        briefing = default_job_specs()[0]
        stamp = "2026-11-01T08:00:00+00:00"
        api.seed(briefing, id="bbbbbbbbbbbb", created_at=stamp)
        api.seed(briefing, id="aaaaaaaaaaaa", created_at=stamp)
        api.seed(briefing, id="cccccccccccc", created_at=stamp)

        report = register_jobs(api, [briefing])

        self.assertTrue(report.ok)
        self.assertEqual([job["id"] for job in api.jobs], ["aaaaaaaaaaaa"])

    def test_creation_times_are_compared_as_instants_not_as_text(self) -> None:
        api = FakeCronApi()
        briefing = default_job_specs()[0]
        # 09:00+02:00 is 07:00 UTC and is earlier than 08:00+00:00.
        api.seed(briefing, id="bbbbbbbbbbbb", created_at="2026-11-01T08:00:00+00:00")
        api.seed(briefing, id="cccccccccccc", created_at="2026-11-01T09:00:00+02:00")

        register_jobs(api, [briefing])

        self.assertEqual([job["id"] for job in api.jobs], ["cccccccccccc"])

    def test_a_record_without_a_creation_time_is_not_preferred(self) -> None:
        api = FakeCronApi()
        briefing = default_job_specs()[0]
        api.seed(briefing, id="aaaaaaaaaaaa", created_at=None)
        api.seed(briefing, id="bbbbbbbbbbbb", created_at="not a time")
        api.seed(briefing, id="cccccccccccc", created_at="2026-11-01T08:00:00+00:00")

        register_jobs(api, [briefing])

        self.assertEqual([job["id"] for job in api.jobs], ["cccccccccccc"])

    def test_the_kept_duplicate_is_updated_and_the_others_removed(self) -> None:
        api = FakeCronApi()
        briefing = default_job_specs()[0]
        first_id = api.seed(dataclasses.replace(briefing, schedule="0 7 * * *"))
        api.seed(briefing)

        report = register_jobs(api, [briefing])

        self.assertTrue(report.ok)
        self.assertEqual(len(api.jobs), 1)
        self.assertEqual(api.jobs[0]["id"], first_id)
        self.assertEqual(api.jobs[0]["schedule"]["expr"], "0 8 * * *")
        self.assertEqual([item.job_id for item in report.updated], [first_id])
        self.assertEqual(len(report.removed_duplicates), 1)

    def test_duplicates_are_still_removed_when_the_update_fails(self) -> None:
        api = FakeCronApi()
        briefing = default_job_specs()[0]
        first_id = api.seed(briefing, deliver="local")
        api.seed(briefing)
        api.fail_on.add("update")

        report = register_jobs(api, [briefing])

        self.assertFalse(report.ok)
        self.assertEqual([error.stage for error in report.errors], ["update"])
        self.assertEqual([job["id"] for job in api.jobs], [first_id])

    def test_a_failed_removal_is_reported_and_the_rest_continues(self) -> None:
        api = FakeCronApi()
        specs = default_job_specs()
        api.seed(specs[0])
        extra_id = api.seed(specs[0])
        api.fail_on.add("remove")

        report = register_jobs(api, specs)

        self.assertEqual(
            [(error.stage, error.job_id) for error in report.errors], [("remove", extra_id)]
        )
        self.assertEqual(names_of(report, "created"), ["a3-recap", "a3-watcher"])


class UpdateInPlaceTests(unittest.TestCase):
    def test_schedule_drift_is_updated_in_place_with_the_id_unchanged(self) -> None:
        api = FakeCronApi()
        register_jobs(api, default_job_specs())
        ids = api.ids()
        briefing = api.named("a3-briefing")[0]
        briefing["schedule"] = {"kind": "cron", "expr": "30 6 * * *", "display": "30 6 * * *"}
        briefing["schedule_display"] = "30 6 * * *"

        report = register_jobs(api, default_job_specs())

        self.assertTrue(report.ok)
        self.assertEqual(api.ids(), ids)
        self.assertEqual(api.named("a3-briefing")[0]["schedule"]["expr"], "0 8 * * *")
        self.assertEqual(names_of(report, "updated"), ["a3-briefing"])
        self.assertEqual(report.updated[0].fields, ("schedule",))
        self.assertEqual(names_of(report, "unchanged"), ["a3-recap", "a3-watcher"])
        self.assertEqual(api.update_calls, [(ids["a3-briefing"][0], {"schedule": "0 8 * * *"})])
        self.assertEqual(api.count("create"), 3)
        self.assertEqual(api.count("remove"), 0)

    def test_only_the_fields_that_differ_are_sent(self) -> None:
        cases: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
            ("timezone", {"timezone": "Europe/Lisbon"}, {"timezone": "America/Los_Angeles"}),
            ("deliver", {"deliver": "local"}, {"deliver": "telegram"}),
            ("prompt", {"prompt": "an older prompt"}, {"prompt": BRIEFING_PROMPT}),
            ("script", {"script": "gate.py"}, {"script": None}),
            ("no_agent", {"no_agent": True}, {"no_agent": False}),
            ("catch_up", {"catch_up": False}, {"catch_up": True}),
            ("grace_minutes", {"grace_minutes": 30}, {"grace_minutes": 120}),
        ]
        for field, drift, expected in cases:
            with self.subTest(field=field):
                api = FakeCronApi()
                briefing = default_job_specs()[0]
                job_id = api.seed(briefing, **drift)
                report = register_jobs(api, [briefing])
                self.assertTrue(report.ok)
                self.assertEqual(api.update_calls, [(job_id, expected)])
                self.assertEqual(report.updated[0].fields, (field,))
                self.assertEqual(register_jobs(api, [briefing]).updated, ())

    def test_optional_fields_set_in_the_spec_are_applied_and_then_stable(self) -> None:
        api = FakeCronApi()
        plain = default_job_specs()[2]
        job_id = api.seed(plain)
        gated = dataclasses.replace(plain, script="a3_gate.py", catch_up=False, grace_minutes=0)

        report = register_jobs(api, [gated])

        self.assertEqual(report.updated[0].fields, ("script", "catch_up", "grace_minutes"))
        job = api.by_id(job_id)
        self.assertEqual(job["script"], "a3_gate.py")
        self.assertIs(job["catch_up"], False)
        self.assertEqual(job["grace_minutes"], 0)
        second = register_jobs(api, [gated])
        self.assertEqual(names_of(second, "unchanged"), [plain.name])
        self.assertEqual(len(api.update_calls), 1)

    def test_scheduler_owned_fields_are_untouched(self) -> None:
        api = FakeCronApi()
        briefing = default_job_specs()[0]
        owned: dict[str, Any] = {
            "next_run_at": "2026-11-03T08:00:00-08:00",
            "last_run_at": "2026-11-02T08:00:04-08:00",
            "last_status": "ok",
            "state": "scheduled",
            "enabled": True,
            "repeat": {"times": None, "completed": 7},
            "last_dispatch": {
                "scheduled_at": "2026-11-02T08:00:00-08:00",
                "dispatched_at": "2026-11-02T08:00:01-08:00",
                "lateness_seconds": 1.0,
                "kind": "on_time",
            },
            "canonical_completions": ["exec-1", "exec-2"],
            "pending_slot": None,
            "failure_streak": 0,
            "origin": None,
        }
        job_id = api.seed(briefing, deliver="local", prompt="old", **owned)
        created_at = api.by_id(job_id)["created_at"]

        report = register_jobs(api, [briefing])

        self.assertTrue(report.ok)
        job = api.by_id(job_id)
        for key, value in owned.items():
            self.assertEqual(job[key], value, key)
        self.assertEqual(job["created_at"], created_at)
        self.assertEqual(job["name"], briefing.name)
        for _, sent in api.update_calls:
            self.assertEqual(SCHEDULER_OWNED_FIELDS.intersection(sent), frozenset())
            self.assertTrue(set(sent).issubset(AUTHORED_FIELDS))

    def test_a_paused_job_is_found_and_not_recreated_or_resumed(self) -> None:
        api = FakeCronApi()
        specs = default_job_specs()
        paused_id = api.seed(
            specs[1],
            enabled=False,
            state="paused",
            paused_at="2026-11-01T09:00:00+00:00",
            paused_reason="operator pause",
            next_run_at=None,
        )

        report = register_jobs(api, specs)

        self.assertTrue(report.ok)
        self.assertEqual(names_of(report, "created"), ["a3-briefing", "a3-watcher"])
        self.assertEqual([item.job_id for item in report.unchanged], [paused_id])
        self.assertEqual(report.paused, ("a3-recap",))
        self.assertEqual(len(api.named("a3-recap")), 1)
        job = api.by_id(paused_id)
        self.assertIs(job["enabled"], False)
        self.assertEqual(job["state"], "paused")
        self.assertEqual(job["paused_reason"], "operator pause")
        self.assertIsNone(job["next_run_at"])

    def test_a_paused_job_with_drift_is_updated_but_stays_paused(self) -> None:
        api = FakeCronApi()
        recap = default_job_specs()[1]
        paused_id = api.seed(recap, enabled=False, state="paused", deliver="local")

        report = register_jobs(api, [recap])

        self.assertEqual([item.job_id for item in report.updated], [paused_id])
        job = api.by_id(paused_id)
        self.assertEqual(job["deliver"], "telegram")
        self.assertEqual(job["state"], "paused")
        self.assertIs(job["enabled"], False)
        self.assertEqual(report.paused, ("a3-recap",))

    def test_unrelated_jobs_are_untouched(self) -> None:
        api = FakeCronApi()
        other = JobSpec(
            name="user-reminder",
            schedule="15 12 * * 1",
            timezone="",
            deliver="origin",
            prompt="a job the user made in chat",
        )
        api.seed(other)
        api.seed(other)  # even a duplicated unrelated name is left alone
        api.seed(
            JobSpec(
                name="A3-Briefing",  # the match is exact, so this is unrelated
                schedule="0 5 * * *",
                timezone="",
                deliver="local",
                prompt="different case",
            )
        )
        before = copy.deepcopy(api.jobs)

        report = register_jobs(api, default_job_specs())

        self.assertTrue(report.ok)
        self.assertEqual(api.jobs[:3], before)
        self.assertEqual(len(api.jobs), 6)
        self.assertEqual(names_of(report, "created"), list(REQUIRED_JOB_NAMES))
        self.assertEqual(report.removed_duplicates, ())
        touched = {job_id for op, job_id in api.calls if op in ("update", "remove")}
        self.assertEqual(touched, set())


class ScheduleComparisonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = default_job_specs()[0]

    def record(self, schedule: object) -> dict[str, Any]:
        return {
            "id": "aaaaaaaaaaaa",
            "name": self.spec.name,
            "prompt": self.spec.prompt,
            "deliver": self.spec.deliver,
            "timezone": self.spec.timezone,
            "catch_up": self.spec.catch_up,
            "grace_minutes": self.spec.grace_minutes,
            "enabled_toolsets": [],
            "schedule": schedule,
        }

    def test_cron_kind_is_compared_by_expr_and_ignores_display(self) -> None:
        stored = self.record({"kind": "cron", "expr": "0 8 * * *", "display": "every day 8am"})
        self.assertEqual(authored_updates(stored, self.spec), {})

    def test_spacing_differences_are_not_drift(self) -> None:
        stored = self.record({"kind": "cron", "expr": "0  8 * * *", "display": "x"})
        self.assertEqual(authored_updates(stored, self.spec), {})

    def test_a_different_expr_is_drift(self) -> None:
        stored = self.record({"kind": "cron", "expr": "0 9 * * *", "display": "0 9 * * *"})
        self.assertEqual(authored_updates(stored, self.spec), {"schedule": "0 8 * * *"})

    def test_interval_kind_is_compared_by_display(self) -> None:
        spec = JobSpec("a3-watcher", "every 5m", "", "local", "p")
        stored = {
            "id": "aaaaaaaaaaaa",
            "name": "a3-watcher",
            "prompt": "p",
            "deliver": "local",
            "schedule": {"kind": "interval", "minutes": 5, "display": "every 5m"},
        }
        self.assertEqual(authored_updates(stored, spec), {})
        stored["schedule"] = {"kind": "interval", "minutes": 10, "display": "every 10m"}
        self.assertEqual(authored_updates(stored, spec), {"schedule": "every 5m"})

    def test_a_missing_or_malformed_schedule_is_drift(self) -> None:
        for schedule in (None, {}, 5, {"kind": "cron"}):
            with self.subTest(schedule=schedule):
                self.assertEqual(
                    authored_updates(self.record(schedule), self.spec), {"schedule": "0 8 * * *"}
                )

    def test_absent_optional_keys_equal_unset_spec_values(self) -> None:
        stored = self.record({"kind": "cron", "expr": "0 8 * * *", "display": "0 8 * * *"})
        for key in (*_OPTIONAL_KEYS, "enabled_toolsets"):
            del stored[key]
        spec = JobSpec(self.spec.name, "0 8 * * *", "", self.spec.deliver, self.spec.prompt)
        self.assertEqual(authored_updates(stored, spec), {})
        stored["enabled_toolsets"] = None
        self.assertEqual(authored_updates(stored, spec), {})

    def test_an_empty_tool_list_is_a_real_value_and_not_unset(self) -> None:
        """An empty list means no toolset at all; an unset list means the cron row applies."""
        stored = self.record({"kind": "cron", "expr": "0 8 * * *", "display": "0 8 * * *"})
        unset = dataclasses.replace(self.spec, enabled_toolsets=None)
        self.assertEqual(authored_updates(stored, unset), {"enabled_toolsets": None})
        self.assertEqual(authored_updates(stored, self.spec), {})
        stored["enabled_toolsets"] = ["a3_assistant", " ", "no_mcp"]
        self.assertEqual(authored_updates(stored, self.spec), {"enabled_toolsets": []})
        stored["enabled_toolsets"] = "a3_assistant"
        self.assertEqual(authored_updates(stored, self.spec), {"enabled_toolsets": []})

    def test_a_zero_grace_is_a_real_value_and_not_unset(self) -> None:
        stored = self.record({"kind": "cron", "expr": "0 8 * * *", "display": "0 8 * * *"})
        stored["grace_minutes"] = 0
        unset = dataclasses.replace(self.spec, grace_minutes=None)
        self.assertEqual(authored_updates(stored, unset), {"grace_minutes": None})


class FailureReportingTests(unittest.TestCase):
    def test_an_api_that_raises_on_create_is_reported_not_raised(self) -> None:
        api = FakeCronApi()
        api.fail_on.add("create")

        report = register_jobs(api, default_job_specs())

        self.assertFalse(report.ok)
        self.assertEqual(report.created, ())
        self.assertEqual([error.name for error in report.errors], list(REQUIRED_JOB_NAMES))
        for error in report.errors:
            self.assertEqual(error.stage, "create")
            self.assertEqual(error.error_type, "ValueError")
        self.assertEqual(api.jobs, [])

    def test_one_failing_create_does_not_stop_the_other_jobs(self) -> None:
        class FlakyApi(FakeCronApi):
            def create_job(self, spec: JobSpec) -> str:
                if spec.name == "a3-recap":
                    self.calls.append(("create", spec.name))
                    raise OSError("disk says no")
                return super().create_job(spec)

        api = FlakyApi()
        report = register_jobs(api, default_job_specs())

        self.assertEqual(names_of(report, "created"), ["a3-briefing", "a3-watcher"])
        self.assertEqual([(e.name, e.stage) for e in report.errors], [("a3-recap", "create")])

    def test_a_failing_list_creates_nothing(self) -> None:
        api = FakeCronApi()
        api.seed(default_job_specs()[0])
        api.fail_on.add("list")

        report = register_jobs(api, default_job_specs())

        self.assertFalse(report.ok)
        self.assertEqual([(e.name, e.stage) for e in report.errors], [("*", "list")])
        self.assertEqual(api.count("create"), 0)
        self.assertEqual(len(api.jobs), 1)

    def test_an_unavailable_store_is_reported_not_raised(self) -> None:
        api = FakeCronApi()
        api.unavailable = True
        report = register_jobs(api, default_job_specs())
        self.assertEqual([e.error_type for e in report.errors], ["RegistrationUnavailable"])

    def test_a_failing_update_is_reported_with_the_job_id(self) -> None:
        api = FakeCronApi()
        briefing = default_job_specs()[0]
        job_id = api.seed(briefing, deliver="local")
        api.fail_on.add("update")

        report = register_jobs(api, [briefing])

        self.assertEqual(
            [(e.name, e.stage, e.job_id) for e in report.errors],
            [("a3-briefing", "update", job_id)],
        )
        self.assertEqual(report.updated, ())
        self.assertEqual(len(api.jobs), 1)

    def test_an_api_whose_every_call_raises_is_contained(self) -> None:
        class BrokenApi:
            def list_jobs(self) -> list[dict[str, Any]]:
                raise RuntimeError("boom")

            def create_job(self, spec: JobSpec) -> str:
                raise RuntimeError("boom")

            def update_job(self, job_id: str, updates: Mapping[str, Any]) -> None:
                raise RuntimeError("boom")

            def remove_job(self, job_id: str) -> None:
                raise RuntimeError("boom")

        report = register_jobs(BrokenApi(), default_job_specs())
        self.assertFalse(report.ok)
        self.assertEqual(len(report.errors), 1)

    def test_malformed_listing_entries_are_ignored(self) -> None:
        api = FakeCronApi()
        briefing = default_job_specs()[0]
        job_id = api.seed(briefing)
        junk: list[Any] = [None, "text", 7, {"id": "x"}, {"name": None, "id": "y"}]

        class JunkApi(FakeCronApi):
            def list_jobs(self) -> list[dict[str, Any]]:
                return junk + super().list_jobs()

        junk_api = JunkApi()
        junk_api.jobs = api.jobs
        report = register_jobs(junk_api, [briefing])
        self.assertTrue(report.ok)
        self.assertEqual([item.job_id for item in report.unchanged], [job_id])

    def test_an_existing_job_without_an_id_is_reported_and_not_duplicated(self) -> None:
        api = FakeCronApi()
        briefing = default_job_specs()[0]
        api.seed(briefing, id="")

        report = register_jobs(api, [briefing])

        self.assertEqual([(e.name, e.stage) for e in report.errors], [("a3-briefing", "match")])
        self.assertEqual(api.count("create"), 0)
        self.assertEqual(len(api.jobs), 1)

    def test_bad_specs_are_reported_and_the_good_ones_registered(self) -> None:
        api = FakeCronApi()
        good = default_job_specs()[0]
        specs = [
            good,
            JobSpec("", "0 8 * * *", "", "local", "p"),
            JobSpec(good.name, "0 9 * * *", "", "local", "second with the same name"),
            JobSpec("no-schedule", "  ", "", "local", "p"),
        ]

        report = register_jobs(api, specs)

        self.assertEqual(names_of(report, "created"), [good.name])
        self.assertEqual([error.stage for error in report.errors], ["spec", "spec", "spec"])
        self.assertEqual(len(api.jobs), 1)
        self.assertEqual(api.jobs[0]["schedule"]["expr"], "0 8 * * *")

    def test_error_detail_is_bounded_and_ascii(self) -> None:
        class LoudApi(FakeCronApi):
            def create_job(self, spec: JobSpec) -> str:
                raise ValueError("x" * 1000 + chr(0xA7) + "\nline two")

        report = register_jobs(LoudApi(), [default_job_specs()[0]])
        detail = report.errors[0].detail
        self.assertLessEqual(len(detail), 200)
        self.assertTrue(detail.isascii())
        self.assertNotIn("\n", detail)

    def test_an_empty_spec_list_does_nothing(self) -> None:
        api = FakeCronApi()
        api.seed(default_job_specs()[0])
        report = register_jobs(api, [])
        self.assertTrue(report.ok)
        self.assertEqual(report, RegistrationReport())
        self.assertEqual(len(api.jobs), 1)


class RestoreTests(unittest.TestCase):
    def test_after_a_restore_of_an_older_list_only_the_missing_job_is_recreated(self) -> None:
        api = FakeCronApi()
        specs = default_job_specs()
        # The snapshot was taken when only two jobs existed.
        register_jobs(api, specs[:2])
        restored = copy.deepcopy(api.jobs)
        ids_in_snapshot = api.ids()
        # Later the third job was added, then the container was replaced.
        register_jobs(api, specs)
        self.assertEqual(len(api.jobs), 3)

        api_after_restore = FakeCronApi()
        api_after_restore.jobs = restored
        report = register_jobs(api_after_restore, specs)

        self.assertTrue(report.ok)
        self.assertEqual(names_of(report, "created"), ["a3-watcher"])
        self.assertEqual(names_of(report, "unchanged"), ["a3-briefing", "a3-recap"])
        self.assertEqual(api_after_restore.count("create"), 1)
        self.assertEqual(api_after_restore.count("update"), 0)
        self.assertEqual(api_after_restore.count("remove"), 0)
        after = api_after_restore.ids()
        self.assertEqual(after["a3-briefing"], ids_in_snapshot["a3-briefing"])
        self.assertEqual(after["a3-recap"], ids_in_snapshot["a3-recap"])
        self.assertEqual(len(after["a3-watcher"]), 1)
        self.assertEqual(len(api_after_restore.jobs), 3)

    def test_after_a_restore_of_an_older_definition_the_job_is_updated_in_place(self) -> None:
        api = FakeCronApi()
        specs = default_job_specs()
        old_briefing = dataclasses.replace(
            specs[0], schedule="0 7 * * *", prompt="an earlier prompt"
        )
        register_jobs(api, (old_briefing, specs[1], specs[2]))
        ids = api.ids()

        report = register_jobs(api, specs)

        self.assertEqual(api.ids(), ids)
        self.assertEqual(report.updated[0].fields, ("schedule", "prompt"))
        self.assertEqual(api.count("create"), 3)


class RunNowLineTests(unittest.TestCase):
    """The allow-list line of the run-now operator (T-PRO-07, T-PRO-12)."""

    def test_the_line_lists_the_briefing_then_the_recap_and_never_the_watcher(self) -> None:
        report = RegistrationReport(
            created=(JobResult("a3-recap", RECAP_ID), JobResult("a3-watcher", WATCHER_ID)),
            unchanged=(JobResult("a3-briefing", BRIEFING_ID),),
        )
        self.assertEqual(
            report.run_now_env_line(),
            f"A3_RUN_NOW_JOBS=a3-briefing={BRIEFING_ID},a3-recap={RECAP_ID}",
        )

    def test_the_operator_reads_the_line_as_its_allow_list(self) -> None:
        report = RegistrationReport(
            updated=(JobResult("a3-briefing", BRIEFING_ID, ("prompt",)),),
            unchanged=(JobResult("a3-recap", RECAP_ID),),
        )
        name, _, value = report.run_now_env_line().partition("=")
        settings = run_now.load_settings({name: value})
        self.assertEqual(dict(settings.jobs), {"a3-briefing": BRIEFING_ID, "a3-recap": RECAP_ID})
        self.assertEqual(settings.problems, ())

    def test_a_job_whose_update_failed_is_still_listed(self) -> None:
        report = RegistrationReport(
            unchanged=(JobResult("a3-briefing", BRIEFING_ID),),
            errors=(JobError("a3-recap", "update", "ValueError", "no", RECAP_ID),),
        )
        self.assertEqual(
            report.run_now_env_line(),
            f"A3_RUN_NOW_JOBS=a3-briefing={BRIEFING_ID},a3-recap={RECAP_ID}",
        )

    def test_a_name_without_a_kept_job_is_left_out(self) -> None:
        cases = {
            "create failed": JobError("a3-recap", "create", "ValueError"),
            "a duplicate was not removed": JobError(
                "a3-recap", "remove", "ValueError", "", "9" * 12
            ),
            "no usable id": JobError("a3-recap", "match", "ValueError"),
        }
        for label, error in cases.items():
            with self.subTest(case=label):
                report = RegistrationReport(
                    created=(JobResult("a3-briefing", BRIEFING_ID),), errors=(error,)
                )
                self.assertEqual(
                    report.run_now_env_line(), f"A3_RUN_NOW_JOBS=a3-briefing={BRIEFING_ID}"
                )
        listing = RegistrationReport(errors=(JobError("*", "list", "RegistrationUnavailable"),))
        self.assertEqual(listing.run_now_env_line(), "A3_RUN_NOW_JOBS=")

    def test_an_id_of_another_form_is_left_out(self) -> None:
        not_text: list[Any] = [None, 123456789012, b"0123456789ab"]
        for bad in (
            "ABCDEF012345",
            "0123456789a",
            "0123456789abc",
            "",
            f"{BRIEFING_ID},a3-watcher={WATCHER_ID}",
            f"{BRIEFING_ID}\n",
            *not_text,
        ):
            with self.subTest(job_id=bad):
                report = RegistrationReport(
                    created=(JobResult("a3-briefing", bad), JobResult("a3-recap", RECAP_ID))
                )
                self.assertEqual(report.run_now_env_line(), f"A3_RUN_NOW_JOBS=a3-recap={RECAP_ID}")

    def test_the_ids_follow_the_store_through_duplicates_and_failures(self) -> None:
        api = FakeCronApi()
        briefing, recap, _ = default_job_specs()
        kept_briefing = api.seed(briefing)
        api.seed(briefing)
        kept_recap = api.seed(recap, deliver="local")
        api.fail_on.add("update")

        report = register_jobs(api, default_job_specs())

        self.assertFalse(report.ok)
        self.assertEqual(
            report.run_now_env_line(),
            f"A3_RUN_NOW_JOBS=a3-briefing={kept_briefing},a3-recap={kept_recap}",
        )
        api.fail_on.clear()
        self.assertEqual(
            register_jobs(api, default_job_specs()).run_now_env_line(), report.run_now_env_line()
        )


class SecurityBaselineTests(unittest.TestCase):
    """T-SEC-18: the stored jobs pass the cron job check of the security baseline."""

    def test_the_stored_jobs_pass_the_cron_job_check_in_both_delivery_modes(self) -> None:
        for chat in ("", OWNER_CHAT, GROUP_CHAT):
            with self.subTest(chat=chat):
                api = FakeCronApi()
                register_jobs(api, default_job_specs(settings_of(A3_OWNER_TELEGRAM_CHAT_ID=chat)))
                self.assertEqual(len(api.jobs), 3)
                self.assertEqual(isolation.check_cron_jobs(api.jobs), ())


class LoggingTests(unittest.TestCase):
    def test_log_lines_use_the_registration_kind_and_carry_no_prompt(self) -> None:
        api = FakeCronApi()
        logger = RecordingLogger()
        api.seed(default_job_specs()[0], prompt="older prompt text")
        api.seed(default_job_specs()[0])

        register_jobs(api, default_job_specs(), logger=logger)

        kinds = {kind for kind, _ in logger.records}
        self.assertEqual(kinds, {"registration"})
        actions = [fields.get("action") for _, fields in logger.records if "action" in fields]
        self.assertEqual(
            actions, ["updated", "removed_duplicate", "created", "created"], logger.records
        )
        summary = logger.records[-1][1]
        self.assertEqual(summary["event"], "summary")
        self.assertEqual(summary["outcome"], "ok")
        self.assertEqual(
            (summary["created"], summary["updated"], summary["removed"], summary["errors"]),
            (2, 1, 1, 0),
        )
        text = json.dumps([fields for _, fields in logger.records])
        for spec in default_job_specs():
            self.assertNotIn(spec.prompt, text)
        self.assertNotIn("older prompt text", text)

    def test_the_real_logger_keeps_every_field_of_a_registration_line(self) -> None:
        # The structured logger drops any field that is not in its allowlist, so a
        # field name it does not know would vanish without a trace.
        api = FakeCronApi()
        api.seed(default_job_specs()[0], prompt="older prompt text")
        api.seed(default_job_specs()[0])
        api.fail_on.add("create")
        stream = io.StringIO()

        report = register_jobs(api, default_job_specs(), logger=JsonLogger(stream))

        lines = json_lines(stream.getvalue())
        self.assertEqual({line["kind"] for line in lines}, {"registration"})
        self.assertEqual({line["component"] for line in lines}, {"a3-state"})
        jobs = [line for line in lines if line["event"] == "job"]
        self.assertEqual(
            [line["action"] for line in jobs], ["updated", "removed_duplicate", "error", "error"]
        )
        updated = jobs[0]
        self.assertEqual(updated["job"], default_job_specs()[0].name)
        self.assertEqual(updated["job_id"], report.updated[0].job_id)
        self.assertTrue(updated["job_id"])
        self.assertEqual(updated["fields"], ["prompt"], "names of the changed fields only")
        failed = jobs[2]
        self.assertEqual((failed["stage"], failed["error_type"]), ("create", "ValueError"))
        self.assertEqual(failed["job_id"], "")
        summary = lines[-1]
        self.assertEqual(
            {name: summary[name] for name in ("created", "updated", "unchanged", "removed")},
            {"created": 0, "updated": 1, "unchanged": 0, "removed": 1},
        )
        self.assertEqual(
            (summary["errors"], summary["paused"], summary["outcome"]), (2, 0, "errors")
        )
        for line in lines:
            self.assertNotIn("jobId", line)
            self.assertNotIn("errorType", line)
        self.assertNotIn("older prompt text", stream.getvalue())
        for spec in default_job_specs():
            self.assertNotIn(spec.prompt, stream.getvalue())

    def test_a_kept_paused_job_is_logged_with_its_id(self) -> None:
        api = FakeCronApi()
        spec = default_job_specs()[0]
        paused_id = api.seed(spec, enabled=False, state="paused")
        stream = io.StringIO()

        register_jobs(api, (spec,), logger=JsonLogger(stream))

        lines = json_lines(stream.getvalue())
        kept = [line for line in lines if line.get("action") == "paused_kept"]
        self.assertEqual([(line["job"], line["job_id"]) for line in kept], [(spec.name, paused_id)])
        self.assertEqual(lines[-1]["paused"], 1)

    def test_an_error_line_names_the_exception_type_but_not_its_text(self) -> None:
        api = FakeCronApi()
        api.fail_on.add("create")
        logger = RecordingLogger()

        report = register_jobs(api, [default_job_specs()[0]], logger=logger)

        self.assertIn("fake create failure", report.errors[0].detail)
        text = json.dumps([fields for _, fields in logger.records])
        self.assertIn("ValueError", text)
        self.assertNotIn("fake create failure", text)
        self.assertEqual(logger.records[-1][1]["outcome"], "errors")

    def test_a_logger_that_raises_does_not_break_registration(self) -> None:
        api = FakeCronApi()
        report = register_jobs(api, default_job_specs(), logger=RaisingLogger())
        self.assertTrue(report.ok)
        self.assertEqual(len(api.jobs), 3)

    def test_report_to_dict_is_json_ready_and_holds_no_prompt(self) -> None:
        api = FakeCronApi()
        api.fail_on.add("update")
        api.seed(default_job_specs()[0], deliver="local")
        report = register_jobs(api, default_job_specs())
        data = report.to_dict()
        stream = io.StringIO()
        json.dump(data, stream)
        self.assertIs(data["ok"], False)
        self.assertEqual(len(data["created"]), 2)
        self.assertEqual(data["errors"][0]["stage"], "update")
        for spec in default_job_specs():
            self.assertNotIn(spec.prompt, stream.getvalue())


class FakeHermesJobsModule:
    """Stand-in for the Hermes ``cron.jobs`` module, with its call shapes (test double)."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.list_kwargs: list[dict[str, Any]] = []
        self.create_kwargs: list[dict[str, Any]] = []
        self.update_args: list[tuple[str, dict[str, Any]]] = []
        self.removed: list[str] = []

    def list_jobs(self, include_disabled: bool = False) -> list[dict[str, Any]]:
        self.list_kwargs.append({"include_disabled": include_disabled})
        jobs = copy.deepcopy(self.records)
        if not include_disabled:
            jobs = [job for job in jobs if job.get("enabled", True)]
        return jobs

    def create_job(
        self,
        prompt: str | None,
        schedule: str,
        name: str | None = None,
        repeat: int | None = None,
        deliver: str | None = None,
        script: str | None = None,
        no_agent: bool = False,
        catch_up: bool | None = None,
        timezone: str | None = None,
        grace_minutes: int | None = None,
        enabled_toolsets: list[str] | None = None,
    ) -> dict[str, Any]:
        self.create_kwargs.append(
            {
                "prompt": prompt,
                "schedule": schedule,
                "name": name,
                "deliver": deliver,
                "script": script,
                "no_agent": no_agent,
                "catch_up": catch_up,
                "timezone": timezone,
                "grace_minutes": grace_minutes,
                "enabled_toolsets": enabled_toolsets,
            }
        )
        record: dict[str, Any] = {
            "id": uuid.uuid4().hex[:12],
            "name": name,
            "prompt": (prompt or "").strip(),
            "schedule": {"kind": "cron", "expr": schedule, "display": schedule},
            "deliver": deliver or "local",
            "script": script,
            "no_agent": no_agent,
            "enabled": True,
            "state": "scheduled",
            "created_at": datetime(2026, 11, 1, tzinfo=UTC).isoformat(),
        }
        if timezone:
            record["timezone"] = timezone
        if catch_up is not None:
            record["catch_up"] = catch_up
        if grace_minutes is not None:
            record["grace_minutes"] = grace_minutes
        # Hermes keeps an explicit empty list as [] (cron/jobs.py _normalize_enabled_toolsets).
        record["enabled_toolsets"] = None if enabled_toolsets is None else list(enabled_toolsets)
        self.records.append(record)
        return record

    def update_job(self, job_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        self.update_args.append((job_id, updates))
        for record in self.records:
            if record["id"] == job_id:
                schedule = updates.get("schedule")
                if isinstance(schedule, str):
                    # Hermes rewrites the caller's dict in place here.
                    updates["schedule"] = {"kind": "cron", "expr": schedule, "display": schedule}
                record.update(updates)
                return record
        return None

    def remove_job(self, job_id: str) -> bool:
        self.removed.append(job_id)
        before = len(self.records)
        self.records = [record for record in self.records if record["id"] != job_id]
        return len(self.records) != before


def patch_cron_module(test: unittest.TestCase, module: object) -> None:
    """Make ``cron.jobs`` load as ``module`` and every other name as usual (test double)."""
    real_import = importlib.import_module

    def load(name: str, package: str | None = None) -> Any:
        return module if name == HermesCronApi.MODULE_NAME else real_import(name, package)

    patcher = mock.patch.object(importlib, "import_module", side_effect=load)
    test.addCleanup(patcher.stop)
    patcher.start()


class HermesAdapterTests(unittest.TestCase):
    def patch_module(self, module: object) -> mock.MagicMock:
        patcher = mock.patch.object(importlib, "import_module", return_value=module)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_without_hermes_every_method_raises_registration_unavailable(self) -> None:
        patcher = mock.patch.object(
            importlib, "import_module", side_effect=ModuleNotFoundError("cron")
        )
        self.addCleanup(patcher.stop)
        patcher.start()
        api = HermesCronApi()
        spec = default_job_specs()[0]
        with self.assertRaises(RegistrationUnavailable):
            api.list_jobs()
        with self.assertRaises(RegistrationUnavailable):
            api.create_job(spec)
        with self.assertRaises(RegistrationUnavailable):
            api.update_job("aaaaaaaaaaaa", {"deliver": "local"})
        with self.assertRaises(RegistrationUnavailable):
            api.remove_job("aaaaaaaaaaaa")

    def test_the_real_import_failure_in_this_environment_is_reported(self) -> None:
        # No patch: the test environment has no Hermes ``cron.jobs`` module.
        self.assertNotIn("cron.jobs", sys.modules)
        report = register_default_jobs(env={})
        self.assertFalse(report.ok)
        self.assertEqual(
            [(e.name, e.stage, e.error_type) for e in report.errors],
            [("*", "list", "RegistrationUnavailable")],
        )
        self.assertEqual(report.created, ())

    def test_the_adapter_imports_cron_jobs_lazily_by_name(self) -> None:
        imported = self.patch_module(FakeHermesJobsModule())
        api = HermesCronApi()
        imported.assert_not_called()
        api.list_jobs()
        imported.assert_called_with("cron.jobs")

    def test_list_asks_for_disabled_jobs_too(self) -> None:
        module = FakeHermesJobsModule()
        module.records.append({"id": "aaaaaaaaaaaa", "name": "a3-recap", "enabled": False})
        self.patch_module(module)
        jobs = HermesCronApi().list_jobs()
        self.assertEqual(module.list_kwargs, [{"include_disabled": True}])
        self.assertEqual([job["id"] for job in jobs], ["aaaaaaaaaaaa"])

    def test_create_passes_the_spec_as_keyword_arguments_and_returns_the_id(self) -> None:
        module = FakeHermesJobsModule()
        self.patch_module(module)
        spec = JobSpec(
            name="a3-watcher",
            schedule="*/5 * * * *",
            timezone="America/Los_Angeles",
            deliver="local",
            prompt="p",
            script="a3_gate.py",
            no_agent=False,
            catch_up=False,
            grace_minutes=2,
        )
        job_id = HermesCronApi().create_job(spec)
        self.assertEqual(job_id, module.records[0]["id"])
        self.assertEqual(
            module.create_kwargs,
            [
                {
                    "prompt": "p",
                    "schedule": "*/5 * * * *",
                    "name": "a3-watcher",
                    "deliver": "local",
                    "script": "a3_gate.py",
                    "no_agent": False,
                    "catch_up": False,
                    "timezone": "America/Los_Angeles",
                    "grace_minutes": 2,
                    "enabled_toolsets": None,
                }
            ],
        )

    def test_an_empty_timezone_is_passed_as_none(self) -> None:
        module = FakeHermesJobsModule()
        self.patch_module(module)
        HermesCronApi().create_job(JobSpec("n", "0 8 * * *", "", "local", "p"))
        self.assertIsNone(module.create_kwargs[0]["timezone"])

    def test_create_without_an_id_in_the_reply_raises(self) -> None:
        class NoIdModule(FakeHermesJobsModule):
            def create_job(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
                return {"name": "n"}

        self.patch_module(NoIdModule())
        with self.assertRaises(RegistrationUnavailable):
            HermesCronApi().create_job(default_job_specs()[0])

    def test_update_passes_a_copy_and_a_missing_job_raises(self) -> None:
        module = FakeHermesJobsModule()
        self.patch_module(module)
        api = HermesCronApi()
        job_id = api.create_job(default_job_specs()[0])
        updates = {"schedule": "0 9 * * *"}
        api.update_job(job_id, updates)
        self.assertEqual(updates, {"schedule": "0 9 * * *"})
        self.assertEqual(module.records[0]["schedule"]["expr"], "0 9 * * *")
        with self.assertRaises(LookupError):
            api.update_job("ffffffffffff", {"deliver": "local"})

    def test_remove_of_a_missing_job_is_not_an_error(self) -> None:
        module = FakeHermesJobsModule()
        self.patch_module(module)
        api = HermesCronApi()
        job_id = api.create_job(default_job_specs()[0])
        api.remove_job(job_id)
        api.remove_job(job_id)
        self.assertEqual(module.removed, [job_id, job_id])
        self.assertEqual(module.records, [])

    def test_register_default_jobs_through_the_adapter_is_idempotent(self) -> None:
        module = FakeHermesJobsModule()
        self.patch_module(module)
        first = register_default_jobs(env={})
        ids = {record["name"]: record["id"] for record in module.records}
        second = register_default_jobs(env={})
        self.assertTrue(first.ok)
        self.assertTrue(second.ok)
        self.assertEqual(names_of(first, "created"), list(REQUIRED_JOB_NAMES))
        self.assertEqual(names_of(second, "unchanged"), list(REQUIRED_JOB_NAMES))
        self.assertEqual(len(module.records), 3)
        self.assertEqual({r["name"]: r["id"] for r in module.records}, ids)
        self.assertEqual(len(module.create_kwargs), 3)
        self.assertEqual(module.update_args, [])


class RegisterDefaultJobsTests(unittest.TestCase):
    """``register_default_jobs``: the settings of the environment reach Hermes."""

    def setUp(self) -> None:
        self.module = FakeHermesJobsModule()
        patch_cron_module(self, self.module)

    def test_the_jobs_are_created_with_the_settings_of_the_environment(self) -> None:
        env = {
            TIMEZONE_ENV: "Europe/Lisbon",
            BRIEFING_TIME_ENV: "07:45",
            OWNER_CHAT_ENV: OWNER_CHAT,
        }

        report = register_default_jobs(env=env)

        self.assertTrue(report.ok)
        created = {call["name"]: call for call in self.module.create_kwargs}
        self.assertEqual(created["a3-briefing"]["schedule"], "45 7 * * *")
        self.assertEqual(created["a3-recap"]["schedule"], "0 18 * * *")
        self.assertEqual(created["a3-watcher"]["schedule"], "*/5 * * * *")
        for call in created.values():
            self.assertEqual(call["timezone"], "Europe/Lisbon")
            self.assertEqual(call["deliver"], f"telegram:{OWNER_CHAT}")
            self.assertIs(call["catch_up"], True)
            self.assertIsNone(call["script"])
            self.assertIs(call["no_agent"], False)
            self.assertEqual(call["enabled_toolsets"], [])
        self.assertEqual(
            [created[name]["grace_minutes"] for name in REQUIRED_JOB_NAMES], [120, 120, None]
        )

    def test_the_timezone_argument_takes_the_place_of_the_variable(self) -> None:
        register_default_jobs(env={TIMEZONE_ENV: "Europe/Lisbon"}, timezone="Asia/Tokyo")
        self.assertEqual({call["timezone"] for call in self.module.create_kwargs}, {"Asia/Tokyo"})

    def test_an_unknown_timezone_argument_leaves_the_jobs_in_the_variable_zone(self) -> None:
        stream = io.StringIO()

        report = register_default_jobs(
            env={TIMEZONE_ENV: "Europe/Lisbon"}, timezone="Nowhere/Town", logger=JsonLogger(stream)
        )

        self.assertTrue(report.ok)
        self.assertEqual(
            {call["timezone"] for call in self.module.create_kwargs}, {"Europe/Lisbon"}
        )
        problems = [line for line in json_lines(stream.getvalue()) if line["event"] == "settings"]
        self.assertEqual([line["problems"] for line in problems], [[OPTION_PROBLEM]])

    def test_arguments_of_the_wrong_type_register_the_defaults_and_never_raise(self) -> None:
        not_a_mapping: Any = 42
        not_text: Any = None

        report = register_default_jobs(env=not_a_mapping, timezone=not_text)

        self.assertTrue(report.ok)
        created = {call["name"]: call for call in self.module.create_kwargs}
        self.assertEqual(sorted(created), sorted(REQUIRED_JOB_NAMES))
        for call in created.values():
            self.assertEqual(
                (call["timezone"], call["deliver"]), ("America/Los_Angeles", "telegram")
            )

    def test_the_delivery_target_is_logged_on_every_run_but_never_the_chat_id(self) -> None:
        for env, mode in (({}, "home_channel"), ({OWNER_CHAT_ENV: HIDDEN_CHAT}, "owner_chat")):
            with self.subTest(mode=mode):
                stream = io.StringIO()
                register_default_jobs(env=env, logger=JsonLogger(stream))
                lines = json_lines(stream.getvalue())
                targets = [line for line in lines if line.get("event") == "delivery_target"]
                self.assertEqual([line["mode"] for line in targets], [mode])
                self.assertEqual(lines[0]["event"], "delivery_target")
                self.assertNotIn(HIDDEN_CHAT, stream.getvalue())
                self.assertNotIn(HIDDEN_CHAT[1:], stream.getvalue())

    def test_the_settings_problems_are_logged_once_and_the_jobs_still_registered(self) -> None:
        stream = io.StringIO()
        env = {BRIEFING_TIME_ENV: "late", TIMEZONE_ENV: "Nowhere/Town", OWNER_CHAT_ENV: "me"}

        report = register_default_jobs(env=env, logger=JsonLogger(stream))

        self.assertTrue(report.ok)
        problems = [line for line in json_lines(stream.getvalue()) if line["event"] == "settings"]
        self.assertEqual(
            [line["problems"] for line in problems],
            [[ZONE_PROBLEM, BRIEFING_PROBLEM, CHAT_PROBLEM]],
        )
        self.assertEqual(len(self.module.records), 3)
        self.assertEqual(self.module.create_kwargs[0]["schedule"], "0 8 * * *")

    def test_no_settings_line_without_a_problem(self) -> None:
        stream = io.StringIO()
        register_default_jobs(env={}, logger=JsonLogger(stream))
        events = [line["event"] for line in json_lines(stream.getvalue())]
        self.assertNotIn("settings", events)

    def test_a_logger_that_raises_does_not_break_registration(self) -> None:
        report = register_default_jobs(env={OWNER_CHAT_ENV: "bad"}, logger=RaisingLogger())
        self.assertTrue(report.ok)
        self.assertEqual(len(self.module.records), 3)


class CommandLineTests(unittest.TestCase):
    """``python -m a3_state register [--print-run-now-env]`` through ``main``."""

    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.env = {"HERMES_HOME": home.name}

    def register(self, *options: str, **env: str) -> tuple[int, list[str]]:
        stream = io.StringIO()
        code = main(["register", *options], env={**self.env, **env}, stdout=stream)
        return code, stream.getvalue().splitlines()

    def test_the_run_now_line_comes_last_with_the_registered_ids(self) -> None:
        module = FakeHermesJobsModule()
        patch_cron_module(self, module)

        code, lines = self.register("--print-run-now-env")

        self.assertEqual(code, 0)
        ids = {record["name"]: record["id"] for record in module.records}
        self.assertEqual(
            lines[-1],
            f"A3_RUN_NOW_JOBS=a3-briefing={ids['a3-briefing']},a3-recap={ids['a3-recap']}",
        )
        self.assertEqual(
            {entry["kind"] for entry in json_lines("\n".join(lines[:-1]))}, {"registration"}
        )
        name, _, value = lines[-1].partition("=")
        allowed = run_now.load_settings({name: value})
        self.assertEqual(
            dict(allowed.jobs), {"a3-briefing": ids["a3-briefing"], "a3-recap": ids["a3-recap"]}
        )
        self.assertEqual(allowed.problems, ())

    def test_registering_again_prints_the_same_line(self) -> None:
        module = FakeHermesJobsModule()
        patch_cron_module(self, module)
        first = self.register("--print-run-now-env")[1][-1]
        second = self.register("--print-run-now-env")[1][-1]
        self.assertEqual(first, second)
        self.assertEqual(len(module.records), 3)

    def test_without_the_option_every_line_is_a_json_log_line(self) -> None:
        module = FakeHermesJobsModule()
        patch_cron_module(self, module)

        code, lines = self.register()

        self.assertEqual(code, 0)
        self.assertEqual(len(module.records), 3)
        self.assertEqual(
            {entry["kind"] for entry in json_lines("\n".join(lines))}, {"registration"}
        )

    def test_without_hermes_the_line_is_empty_and_the_command_still_succeeds(self) -> None:
        # No patch: this environment has no Hermes cron store.
        code, lines = self.register("--print-run-now-env")

        self.assertEqual(code, 0)
        self.assertEqual(lines[-1], "A3_RUN_NOW_JOBS=")
        errors = [
            entry for entry in json_lines("\n".join(lines[:-1])) if entry.get("action") == "error"
        ]
        self.assertEqual(
            [(entry["stage"], entry["error_type"]) for entry in errors],
            [("list", "RegistrationUnavailable")],
        )

    def test_the_option_and_the_environment_reach_the_jobs(self) -> None:
        module = FakeHermesJobsModule()
        patch_cron_module(self, module)

        code, lines = self.register(
            "--timezone",
            "Asia/Tokyo",
            A3_TIMEZONE="Europe/Lisbon",
            A3_RECAP_TIME="17:30",
            A3_OWNER_TELEGRAM_CHAT_ID=HIDDEN_CHAT,
        )

        self.assertEqual(code, 0)
        created = {call["name"]: call for call in module.create_kwargs}
        self.assertEqual({call["timezone"] for call in created.values()}, {"Asia/Tokyo"})
        self.assertEqual(created["a3-recap"]["schedule"], "30 17 * * *")
        self.assertEqual(
            {call["deliver"] for call in created.values()}, {f"telegram:{HIDDEN_CHAT}"}
        )
        modes = [
            entry["mode"]
            for entry in json_lines("\n".join(lines))
            if entry.get("event") == "delivery_target"
        ]
        self.assertEqual(modes, ["owner_chat"])
        self.assertNotIn(HIDDEN_CHAT[1:], "\n".join(lines))

    @staticmethod
    def registration_module(load_module: Any) -> Any:
        """A patch that loads ``a3_state.registration`` through ``load_module`` (test double)."""
        real_import = importlib.import_module

        def load(name: str, package: str | None = None) -> Any:
            if name == "a3_state.registration":
                return load_module()
            return real_import(name, package)

        return mock.patch.object(importlib, "import_module", side_effect=load)

    def test_a_missing_registration_module_still_ends_with_an_empty_line(self) -> None:
        # A boot script may keep only the last line: it must be the run-now line in every case.
        for failure in (ImportError, SyntaxError):
            with self.subTest(failure=failure.__name__):

                def missing(failure: type[Exception] = failure) -> Any:
                    raise failure("test double: the module cannot be loaded")

                with self.registration_module(missing):
                    code, lines = self.register("--print-run-now-env")
                    without = self.register()[1]

                self.assertEqual(code, 0)
                self.assertEqual(lines[-1], "A3_RUN_NOW_JOBS=")
                self.assertEqual(
                    [
                        (entry["event"], entry["ok"], entry["error"], entry["error_type"])
                        for entry in json_lines("\n".join(lines[:-1]))
                    ],
                    [("register", False, "not_available", failure.__name__)],
                )
                # Without the option every line is a JSON log line, the same ones.
                self.assertEqual(untimed(without), untimed(lines[:-1]))

    def test_a_registration_that_raises_still_ends_with_an_empty_line(self) -> None:
        class RaisingRegistration:
            """Test double of the registration module whose entry point raises."""

            def register_default_jobs(self, **_: object) -> RegistrationReport:
                raise RuntimeError("test double: registration broke")

        with self.registration_module(RaisingRegistration):
            code, lines = self.register("--print-run-now-env")

        self.assertEqual(code, 0)
        self.assertEqual(lines[-1], "A3_RUN_NOW_JOBS=")
        self.assertEqual(
            [
                (entry["kind"], entry["event"], entry["ok"], entry["error_type"])
                for entry in json_lines("\n".join(lines[:-1]))
            ],
            [("registration", "register", False, "RuntimeError")],
        )

    def test_only_a_single_run_now_line_is_ever_printed(self) -> None:
        for text in (
            f"A3_RUN_NOW_JOBS=a3-briefing={BRIEFING_ID}\nPATH=/tmp",
            "PATH=/tmp",
            "",
        ):
            with self.subTest(text=text):

                class OddReport:
                    """Test double of a report whose line is not one A3_RUN_NOW_JOBS line."""

                    def run_now_env_line(self, text: str = text) -> str:
                        return text

                class OddRegistration:
                    """Test double of the registration module that returns ``OddReport``."""

                    def register_default_jobs(self, **_: object) -> OddReport:
                        return OddReport()

                with self.registration_module(OddRegistration):
                    code, lines = self.register("--print-run-now-env")

                self.assertEqual((code, lines), (0, ["A3_RUN_NOW_JOBS="]))

    def test_the_empty_line_allows_no_job_to_be_run_now(self) -> None:
        self.assertEqual(EMPTY_RUN_NOW_LINE, f"{registration.RUN_NOW_VARIABLE}=")
        self.assertEqual(EMPTY_RUN_NOW_LINE, RegistrationReport().run_now_env_line())
        name, _, value = EMPTY_RUN_NOW_LINE.partition("=")
        allowed = run_now.load_settings({name: value})
        self.assertEqual((dict(allowed.jobs), allowed.problems), ({}, ()))

    def test_an_unknown_timezone_option_falls_back_to_the_variable(self) -> None:
        module = FakeHermesJobsModule()
        patch_cron_module(self, module)

        code, lines = self.register("--timezone", "Nowhere/Town", A3_TIMEZONE="Asia/Tokyo")

        self.assertEqual(code, 0)
        self.assertEqual({call["timezone"] for call in module.create_kwargs}, {"Asia/Tokyo"})
        settings = [entry for entry in json_lines("\n".join(lines)) if entry["event"] == "settings"]
        self.assertEqual([entry["problems"] for entry in settings], [[OPTION_PROBLEM]])


class SourceFileTests(unittest.TestCase):
    def test_files_are_ascii_and_the_module_starts_with_the_attribution(self) -> None:
        module_path = Path(registration.__file__).resolve()
        for path in (module_path, Path(__file__).resolve()):
            self.assertTrue(path.read_bytes().isascii(), path.name)
        first_line = module_path.read_text(encoding="ascii").splitlines()[0]
        self.assertTrue(
            first_line.startswith(
                "# Adapted from https://github.com/NousResearch/hermes-agent/"
                "blob/v0.22.7/cron/jobs.py - "
            )
        )

    def test_the_module_imports_only_the_standard_library(self) -> None:
        source = Path(registration.__file__).read_text(encoding="ascii")
        imports = [
            line.split()[1].split(".")[0]
            for line in source.splitlines()
            if line.startswith(("import ", "from "))
        ]
        self.assertEqual(
            sorted(set(imports)),
            [
                "__future__",
                "collections",
                "dataclasses",
                "datetime",
                "importlib",
                "os",
                "re",
                "typing",
                "zoneinfo",
            ],
        )


if __name__ == "__main__":
    unittest.main()
