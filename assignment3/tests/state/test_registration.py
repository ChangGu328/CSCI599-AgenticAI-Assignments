"""Tests for the idempotent cron job registration (``a3_state.registration``).

``FakeCronApi`` is a labelled test double of the Hermes v0.22.7 cron store. It
copies the behaviour that matters here: a random 12-hex id per created job, no
check of the name (the same name twice gives two jobs), paused jobs in the
listing, an immutable id, and a schedule stored as a dict. It is not evidence
of how a live Hermes store behaves.
"""

from __future__ import annotations

import copy
import importlib
import io
import json
import sys
import unittest
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

_SRC = str(Path(__file__).resolve().parents[2] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from a3_state import registration  # noqa: E402
from a3_state.logs import JsonLogger  # noqa: E402
from a3_state.registration import (  # noqa: E402
    AUTHORED_FIELDS,
    REQUIRED_JOB_NAMES,
    SCHEDULER_OWNED_FIELDS,
    HermesCronApi,
    JobSpec,
    RegistrationReport,
    RegistrationUnavailable,
    authored_updates,
    default_job_specs,
    register_default_jobs,
    register_jobs,
)

_OPTIONAL_KEYS = ("timezone", "grace_minutes", "catch_up")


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


class DefaultSpecTests(unittest.TestCase):
    def test_default_set_has_exactly_the_three_required_names(self) -> None:
        specs = default_job_specs()
        self.assertEqual(tuple(spec.name for spec in specs), REQUIRED_JOB_NAMES)
        self.assertEqual(REQUIRED_JOB_NAMES, ("a3-briefing", "a3-recap", "a3-watcher"))

    def test_default_schedules_delivery_and_timezone(self) -> None:
        specs = {spec.name: spec for spec in default_job_specs()}
        self.assertEqual(specs["a3-briefing"].schedule, "0 8 * * *")
        self.assertEqual(specs["a3-recap"].schedule, "0 18 * * *")
        self.assertEqual(specs["a3-watcher"].schedule, "*/5 * * * *")
        self.assertEqual(specs["a3-briefing"].deliver, "telegram")
        self.assertEqual(specs["a3-recap"].deliver, "telegram")
        self.assertEqual(specs["a3-watcher"].deliver, "local")
        for spec in specs.values():
            self.assertEqual(spec.timezone, "America/Los_Angeles")
            self.assertIn("M6", spec.prompt)
            self.assertIsNone(spec.script)
            self.assertFalse(spec.no_agent)

    def test_timezone_argument_is_applied_to_every_job(self) -> None:
        for spec in default_job_specs("Europe/Lisbon"):
            self.assertEqual(spec.timezone, "Europe/Lisbon")

    def test_docstrings_say_the_schedules_and_prompts_are_provisional(self) -> None:
        self.assertIn("PROVISIONAL", registration.__doc__ or "")
        self.assertIn("PROVISIONAL", default_job_specs.__doc__ or "")
        self.assertIn("M6", default_job_specs.__doc__ or "")

    def test_authored_and_scheduler_owned_fields_do_not_overlap(self) -> None:
        self.assertEqual(SCHEDULER_OWNED_FIELDS.intersection(AUTHORED_FIELDS), frozenset())
        for owned in ("id", "next_run_at", "last_run_at", "state", "repeat", "last_dispatch"):
            self.assertIn(owned, SCHEDULER_OWNED_FIELDS)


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
        old = JobSpec(
            name=briefing.name,
            schedule="0 7 * * *",
            timezone=briefing.timezone,
            deliver=briefing.deliver,
            prompt=briefing.prompt,
        )
        first_id = api.seed(old)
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
            ("prompt", {"prompt": "an older prompt"}, {}),
            ("script", {"script": "gate.py"}, {"script": None}),
            ("no_agent", {"no_agent": True}, {"no_agent": False}),
            ("catch_up", {"catch_up": False}, {"catch_up": None}),
            ("grace_minutes", {"grace_minutes": 30}, {"grace_minutes": None}),
        ]
        for field, drift, expected in cases:
            with self.subTest(field=field):
                api = FakeCronApi()
                briefing = default_job_specs()[0]
                job_id = api.seed(briefing, **drift)
                report = register_jobs(api, [briefing])
                self.assertTrue(report.ok)
                self.assertEqual(len(api.update_calls), 1)
                sent_id, sent = api.update_calls[0]
                self.assertEqual(sent_id, job_id)
                self.assertEqual(list(sent), [field])
                if expected:
                    self.assertEqual(sent, expected)
                else:
                    self.assertEqual(sent, {"prompt": briefing.prompt})
                self.assertEqual(report.updated[0].fields, (field,))
                self.assertEqual(register_jobs(api, [briefing]).updated, ())

    def test_optional_fields_set_in_the_spec_are_applied_and_then_stable(self) -> None:
        api = FakeCronApi()
        plain = default_job_specs()[2]
        job_id = api.seed(plain)
        gated = JobSpec(
            name=plain.name,
            schedule=plain.schedule,
            timezone=plain.timezone,
            deliver=plain.deliver,
            prompt=plain.prompt,
            script="a3_gate.py",
            no_agent=False,
            catch_up=False,
            grace_minutes=0,
        )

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
        del stored["timezone"]
        spec = JobSpec(self.spec.name, "0 8 * * *", "", self.spec.deliver, self.spec.prompt)
        self.assertEqual(authored_updates(stored, spec), {})

    def test_a_zero_grace_is_a_real_value_and_not_unset(self) -> None:
        stored = self.record({"kind": "cron", "expr": "0 8 * * *", "display": "0 8 * * *"})
        stored["grace_minutes"] = 0
        self.assertEqual(authored_updates(stored, self.spec), {"grace_minutes": None})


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
        old_briefing = JobSpec(
            name="a3-briefing",
            schedule="0 7 * * *",
            timezone=specs[0].timezone,
            deliver="telegram",
            prompt="an earlier prompt",
        )
        register_jobs(api, (old_briefing, specs[1], specs[2]))
        ids = api.ids()

        report = register_jobs(api, specs)

        self.assertEqual(api.ids(), ids)
        self.assertEqual(report.updated[0].fields, ("schedule", "prompt"))
        self.assertEqual(api.count("create"), 3)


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

        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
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

        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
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
    """Stand-in for the Hermes ``cron.jobs`` module, with its call shapes."""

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
        report = register_default_jobs()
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
        first = register_default_jobs()
        ids = {record["name"]: record["id"] for record in module.records}
        second = register_default_jobs()
        self.assertTrue(first.ok)
        self.assertTrue(second.ok)
        self.assertEqual(names_of(first, "created"), list(REQUIRED_JOB_NAMES))
        self.assertEqual(names_of(second, "unchanged"), list(REQUIRED_JOB_NAMES))
        self.assertEqual(len(module.records), 3)
        self.assertEqual({r["name"]: r["id"] for r in module.records}, ids)
        self.assertEqual(len(module.create_kwargs), 3)
        self.assertEqual(module.update_args, [])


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
            ["__future__", "collections", "dataclasses", "datetime", "importlib", "typing"],
        )


if __name__ == "__main__":
    unittest.main()
