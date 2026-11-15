# Adapted from https://github.com/NousResearch/hermes-agent/blob/v0.22.7/cron/jobs.py - the adapter calls mirror that module's create_job, update_job, remove_job and list_jobs.
# ruff: noqa: E501 - only the attribution line above is long; its wording is fixed.
"""Idempotent registration of the assistant's three proactive cron jobs.

Hermes gives every new cron job a random id and never looks at the name, so
calling its ``create_job`` twice with the same name stores two jobs and the
user gets two briefings. The Hermes execution ledger keys completed slots by
job id, so deleting a job and creating it again is just as bad: the ledger
rows of the old id are orphaned and a slot that already ran can fire again
after a restore.

``register_jobs`` therefore reconciles by exact job name:

- no job with the name: create it;
- exactly one: update only the authored fields that differ, in place, so the
  id stays stable;
- more than one: keep the job with the earliest ``created_at`` (ties: the
  smallest id), update it, and remove the others.

Jobs whose names are not in the requested set are never touched, and fields
that the scheduler owns (``next_run_at``, ``state``, ``repeat`` and so on) are
never written. The function never raises: every failure is reported per job in
the returned ``RegistrationReport``.

``default_job_specs`` defines the job set and ``JobSettings.from_env`` reads
its settings at call time:

- ``a3-briefing`` once a day at A3_BRIEFING_TIME (default 08:00), ``a3-recap``
  once a day at A3_RECAP_TIME (default 18:00), ``a3-watcher`` every five
  minutes on the wall clock;
- every job has the explicit time zone A3_TIMEZONE (default
  America/Los_Angeles) and ``catch_up`` on; the daily jobs have a grace of
  120 minutes;
- every job delivers to Telegram: to ``telegram:<A3_OWNER_TELEGRAM_CHAT_ID>``
  when that variable holds a numeric chat id, else to the Telegram home
  channel (``telegram``);
- no job has a script or the ``no_agent`` flag. The a3_assistant plugin
  computes the text of each run in a hook of the ordinary agent run, without
  a model call;
- every job has an empty tool list (Hermes ``enabled_toolsets: []``, which
  gives the run no toolset at all). The hook needs no tool, and a model that
  answers because the hook did not run can read no mailbox, calendar or web
  page: its prompt asks for one fixed notice (the watcher's is silent).

A bad setting falls back to its default and is reported once in the log; it
never stops the registration. ``RegistrationReport.run_now_env_line`` hands
the run-now operator the current ids of the briefing and the recap.
"""

from __future__ import annotations

import importlib
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time
from typing import Any, Protocol
from zoneinfo import ZoneInfo

BRIEFING_JOB = "a3-briefing"
RECAP_JOB = "a3-recap"
WATCHER_JOB = "a3-watcher"
REQUIRED_JOB_NAMES: tuple[str, ...] = (BRIEFING_JOB, RECAP_JOB, WATCHER_JOB)

# The settings of the job set. Each is read from the environment at call time.
TIMEZONE_ENV = "A3_TIMEZONE"
BRIEFING_TIME_ENV = "A3_BRIEFING_TIME"
RECAP_TIME_ENV = "A3_RECAP_TIME"
OWNER_CHAT_ENV = "A3_OWNER_TELEGRAM_CHAT_ID"
# The option of the register command that takes the place of A3_TIMEZONE.
TIMEZONE_OPTION = "--timezone"
DEFAULT_TIMEZONE = "America/Los_Angeles"
DEFAULT_BRIEFING_TIME = time(8, 0)
DEFAULT_RECAP_TIME = time(18, 0)

# Every five minutes on fixed wall-clock minutes (:00, :05, ...): the polling bound of
# T-PRO-06 and the predictable alert minute of T-VID-01.
WATCHER_SCHEDULE = "*/5 * * * *"
DAILY_GRACE_MINUTES = 120

# The Telegram home channel as a deliver target, and the two ways a job reaches the owner.
TELEGRAM = "telegram"
DELIVERY_OWNER_CHAT = "owner_chat"
DELIVERY_HOME_CHANNEL = "home_channel"

# The allow-list of the run-now operator (src/a3_operator/run_now.py): name=id pairs.
RUN_NOW_VARIABLE = "A3_RUN_NOW_JOBS"
RUN_NOW_JOB_NAMES: tuple[str, ...] = (BRIEFING_JOB, RECAP_JOB)

_CLOCK = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
# A Telegram chat id: positive for a user's private chat, negative for a group or channel.
_CHAT_ID = re.compile(r"-?[1-9][0-9]{0,18}")
# The id form Hermes gives a job and its job-run route accepts.
_HERMES_JOB_ID = re.compile(r"[0-9a-f]{12}")


def _prompt(title: str, notice: str) -> str:
    """One fixed job prompt: what renders the job, and the one reply allowed without it.

    A model reads the prompt only when the plugin hook did not run (Hermes skipped a hook
    that ran out of time, or the plugin is not loaded). The job then has no tool, so the
    model cannot read the account data; it is asked for a fixed notice and nothing else, so
    it never invents a briefing, a recap or an alert.
    """
    return (
        f"{title}. The a3_assistant plugin renders this job in code, without a model call, "
        "so normally no model reads this. If you are reading it, the plugin hook did not "
        "run, and this job has no tools on purpose. Do not write the job's content and do "
        "not guess any calendar, mail, weather or deadline details. Never send mail. Reply "
        f"in plain text with exactly this line and nothing else: {notice}"
    )


# The notices a model may give when the hook did not run. The briefing and the recap are
# always delivered, so their notices tell the owner the job could not be made; the
# watcher's notice is silent, because a notice every five minutes would flood the chat
# (the missing check still shows in the logs and in the recap's count of checks).
BRIEFING_NOTICE = (
    "Morning briefing unavailable: the assistant could not prepare it this time. Ask me "
    "in chat for today's calendar, mail and weather."
)
RECAP_NOTICE = (
    "Evening recap unavailable: the assistant could not prepare it this time. Ask me in "
    "chat what is waiting for you."
)
WATCHER_NOTICE = "[SILENT] The watcher check did not run this time."

# The prompts are fixed texts, so registering again never changes a job.
BRIEFING_PROMPT = _prompt("Morning briefing", BRIEFING_NOTICE)
RECAP_PROMPT = _prompt("Evening recap", RECAP_NOTICE)
WATCHER_PROMPT = _prompt("Calendar and mailbox watcher", WATCHER_NOTICE)

# The fields this module authors. Nothing else is ever sent in an update.
AUTHORED_FIELDS: tuple[str, ...] = (
    "schedule",
    "timezone",
    "deliver",
    "prompt",
    "script",
    "no_agent",
    "catch_up",
    "grace_minutes",
    "enabled_toolsets",
)

# Fields that belong to the Hermes scheduler (or identify the job). They are
# listed so that the update path can refuse them even after a coding mistake.
SCHEDULER_OWNED_FIELDS: frozenset[str] = frozenset(
    {
        "id",
        "name",
        "created_at",
        "enabled",
        "state",
        "paused_at",
        "paused_reason",
        "next_run_at",
        "last_run_at",
        "last_status",
        "last_error",
        "last_delivery_error",
        "last_delivery_unverified",
        "last_delivery_queued",
        "last_failure",
        "failure_streak",
        "repeat",
        "last_dispatch",
        "pending_slot",
        "fire_claim",
        "run_claim",
        "canonical_completions",
        "manual_run_at",
        "manual_run_prompt",
        "monitor_state",
        "schedule_display",
        "origin",
    }
)

LOG_KIND = "registration"
MAX_DETAIL_CHARS = 200
_LIST_NAME = "*"


class RegistrationUnavailable(RuntimeError):
    """The Hermes cron store cannot be reached from this process."""


@dataclass(frozen=True)
class JobSpec:
    """The authored definition of one cron job.

    ``schedule`` is the string form Hermes parses (a five-field cron
    expression for the jobs defined here). An empty ``timezone`` means that
    the job inherits the profile timezone. ``enabled_toolsets`` is the job's
    tool allow-list: ``None`` leaves the job on the toolsets of the ``cron``
    platform, and an empty tuple gives it no toolset at all.
    """

    name: str
    schedule: str
    timezone: str
    deliver: str
    prompt: str
    script: str | None = None
    no_agent: bool = False
    catch_up: bool | None = None
    grace_minutes: int | None = None
    enabled_toolsets: tuple[str, ...] | None = None


class CronApi(Protocol):
    """The four cron store operations that registration needs."""

    def list_jobs(self) -> list[dict[str, Any]]:
        """Return every stored job, including paused and disabled ones."""
        ...

    def create_job(self, spec: JobSpec) -> str:
        """Create a job and return its id."""
        ...

    def update_job(self, job_id: str, updates: Mapping[str, Any]) -> None:
        """Change the given fields of one job in place."""
        ...

    def remove_job(self, job_id: str) -> None:
        """Delete one job by id."""
        ...


class RegistrationLogger(Protocol):
    """The part of the structured logger that registration uses."""

    def emit(self, kind: str, **fields: object) -> None: ...


@dataclass(frozen=True)
class JobResult:
    """One job that registration created, updated, kept or removed."""

    name: str
    job_id: str
    fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class JobError:
    """One failed step. ``stage`` is list, spec, match, create, update or remove."""

    name: str
    stage: str
    error_type: str
    detail: str = ""
    job_id: str = ""


@dataclass(frozen=True)
class RegistrationReport:
    """What one ``register_jobs`` call did."""

    created: tuple[JobResult, ...] = ()
    updated: tuple[JobResult, ...] = ()
    unchanged: tuple[JobResult, ...] = ()
    removed_duplicates: tuple[JobResult, ...] = ()
    errors: tuple[JobError, ...] = ()
    # Names of requested jobs whose kept record is paused or disabled.
    # Registration never resumes a job; the caller reports these.
    paused: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        """A JSON-ready form without prompt text."""

        def rows(items: tuple[JobResult, ...]) -> list[dict[str, Any]]:
            return [
                {"name": item.name, "job_id": item.job_id, "fields": list(item.fields)}
                for item in items
            ]

        return {
            "ok": self.ok,
            "created": rows(self.created),
            "updated": rows(self.updated),
            "unchanged": rows(self.unchanged),
            "removed_duplicates": rows(self.removed_duplicates),
            "errors": [
                {
                    "name": item.name,
                    "stage": item.stage,
                    "error_type": item.error_type,
                    "detail": item.detail,
                    "job_id": item.job_id,
                }
                for item in self.errors
            ],
            "paused": list(self.paused),
        }

    def run_now_env_line(self) -> str:
        """``A3_RUN_NOW_JOBS=a3-briefing=<id>,a3-recap=<id>`` for the run-now operator.

        The ids are those of the jobs the scheduler runs, so a run-now goes through the
        same job and the same delivery as a scheduled run (T-PRO-07, T-PRO-12). A job
        whose update failed is listed too: it still exists under its id, with its
        earlier definition. A name whose job could not be created, listed or matched is
        left out, and so is an id of another form than Hermes gives, so that the
        operator refuses that name instead of running a wrong job.
        """
        kept: dict[str, object] = {
            item.name: item.job_id for item in (*self.created, *self.updated, *self.unchanged)
        }
        for error in self.errors:
            if error.stage == "update" and error.job_id:
                kept.setdefault(error.name, error.job_id)
        pairs = []
        for name in RUN_NOW_JOB_NAMES:
            job_id = kept.get(name)
            # A report built by hand may hold anything; only the Hermes id form is listed.
            if isinstance(job_id, str) and _HERMES_JOB_ID.fullmatch(job_id):
                pairs.append(f"{name}={job_id}")
        return f"{RUN_NOW_VARIABLE}={','.join(pairs)}"


@dataclass(frozen=True)
class JobSettings:
    """The settings the three proactive jobs are built from.

    ``owner_chat_id`` is a numeric Telegram chat id or empty. ``problems`` names each
    setting that could not be used and was replaced by its default. A problem never
    repeats the value, because a variable may hold anything.
    """

    timezone: str = DEFAULT_TIMEZONE
    briefing_time: time = DEFAULT_BRIEFING_TIME
    recap_time: time = DEFAULT_RECAP_TIME
    owner_chat_id: str = ""
    problems: tuple[str, ...] = ()

    @property
    def deliver(self) -> str:
        """The deliver target of every job: the owner chat, else the home channel."""
        return f"{TELEGRAM}:{self.owner_chat_id}" if self.owner_chat_id else TELEGRAM

    @property
    def delivery_mode(self) -> str:
        """Which of the two targets ``deliver`` names, for the log; never the chat id."""
        return DELIVERY_OWNER_CHAT if self.owner_chat_id else DELIVERY_HOME_CHANNEL

    @classmethod
    def from_env(cls, env: Mapping[str, str], *, timezone: str = "") -> JobSettings:
        """Read the settings from ``env``. Never raises.

        A non-empty ``timezone`` (the ``--timezone`` option of the register command)
        takes the place of A3_TIMEZONE. An unset variable means its default. A value
        that cannot be used means its default and one problem; for the owner chat the
        default is the Telegram home channel, and for the option it is A3_TIMEZONE.
        A value that is not text counts as unset.
        """
        problems: list[str] = []
        return cls(
            timezone=_zone_choice(env, timezone, problems),
            briefing_time=_clock_setting(env, BRIEFING_TIME_ENV, DEFAULT_BRIEFING_TIME, problems),
            recap_time=_clock_setting(env, RECAP_TIME_ENV, DEFAULT_RECAP_TIME, problems),
            owner_chat_id=_owner_chat_setting(env, problems),
            problems=tuple(problems),
        )


def _setting(env: Mapping[str, str], name: str) -> str:
    """The value of one variable without surrounding white space; empty when unset."""
    try:
        value = env.get(name, "")
    except Exception:  # not a mapping at all: nothing can be read from it
        return ""
    return value.strip() if isinstance(value, str) else ""


def _zone_exists(name: str) -> bool:
    """True when the zone database knows ``name``. Hermes refuses a job in any other zone."""
    try:
        ZoneInfo(name)
    except Exception:  # an unknown or malformed key, or no zone database at all
        return False
    return True


def _zone_choice(env: Mapping[str, str], option: object, problems: list[str]) -> str:
    """An explicit zone for every job (T-PRO-06): the option, else A3_TIMEZONE, else the default.

    An option the zone database does not know is reported and ignored, so the jobs fall
    back to A3_TIMEZONE, the zone the plugin renders the briefing and the recap in
    (``calendar_tools.configured_timezone``), and not to a third zone.
    """
    chosen = option.strip() if isinstance(option, str) else ""
    if chosen:
        if _zone_exists(chosen):
            return chosen
        problems.append(f"{TIMEZONE_OPTION}: not a known IANA time zone, ignored")
    name = _setting(env, TIMEZONE_ENV)
    if not name:
        return DEFAULT_TIMEZONE
    if _zone_exists(name):
        return name
    problems.append(f"{TIMEZONE_ENV}: not a known IANA time zone, using {DEFAULT_TIMEZONE}")
    return DEFAULT_TIMEZONE


def _clock_setting(env: Mapping[str, str], name: str, default: time, problems: list[str]) -> time:
    """A time of day written HH:MM, from 00:00 to 23:59, else ``default``."""
    text = _setting(env, name)
    if not text:
        return default
    match = _CLOCK.fullmatch(text)
    if match is None:
        problems.append(f"{name}: not a time of day as HH:MM, using {default:%H:%M}")
        return default
    return time(int(match.group(1)), int(match.group(2)))


def _owner_chat_setting(env: Mapping[str, str], problems: list[str]) -> str:
    """The owner's numeric Telegram chat id, or empty for the home channel."""
    text = _setting(env, OWNER_CHAT_ENV)
    if text and _CHAT_ID.fullmatch(text) is None:
        problems.append(f"{OWNER_CHAT_ENV}: not a numeric chat id, using the telegram home channel")
        return ""
    return text


def default_job_specs(settings: JobSettings | None = None) -> tuple[JobSpec, ...]:
    """The three proactive jobs, built from ``settings`` (default: every default).

    Every job is a cron schedule with an explicit time zone (T-PRO-06) and has
    ``catch_up`` on, so a slot missed while the instance was down runs once when it is
    back. The watcher polls every five minutes on fixed wall-clock minutes (T-PRO-06,
    T-VID-01); the daily jobs keep a grace of 120 minutes. Every job delivers to a
    Telegram target the security baseline allows and has no script and no ``no_agent``
    flag (T-SEC-18): the a3_assistant plugin renders the text in a hook of the agent
    run, without a model call, so a watcher poll with no change costs no model call
    (T-PRO-06). Every job has an empty tool list, so a model that answers when the hook
    did not run can read nothing and gives its fixed notice.
    """
    chosen = settings if settings is not None else JobSettings()
    return (
        _daily_job(BRIEFING_JOB, chosen.briefing_time, BRIEFING_PROMPT, chosen),
        _daily_job(RECAP_JOB, chosen.recap_time, RECAP_PROMPT, chosen),
        JobSpec(
            name=WATCHER_JOB,
            schedule=WATCHER_SCHEDULE,
            timezone=chosen.timezone,
            deliver=chosen.deliver,
            prompt=WATCHER_PROMPT,
            catch_up=True,
            enabled_toolsets=(),
        ),
    )


def _daily_job(name: str, at: time, prompt: str, settings: JobSettings) -> JobSpec:
    """A job that runs once a day at ``at`` local time (cron fields: minute, hour)."""
    return JobSpec(
        name=name,
        schedule=f"{at.minute} {at.hour} * * *",
        timezone=settings.timezone,
        deliver=settings.deliver,
        prompt=prompt,
        catch_up=True,
        grace_minutes=DAILY_GRACE_MINUTES,
        enabled_toolsets=(),
    )


def _squash(value: object) -> str:
    """Collapse runs of whitespace; a non-string becomes the empty string."""
    return " ".join(value.split()) if isinstance(value, str) else ""


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _optional_text(value: object) -> str | None:
    return _text(value) or None


def _schedule_matches(stored: object, wanted: str) -> bool:
    """Compare a stored Hermes schedule with an authored schedule string.

    A cron schedule is compared by its ``expr``. The ``display`` text is also
    accepted because Hermes keeps the authored string there when it converts
    a natural-language schedule; it is the only comparison available for the
    interval and one-shot kinds.
    """
    want = _squash(wanted)
    if isinstance(stored, Mapping):
        if stored.get("kind") == "cron" and _squash(stored.get("expr")) == want:
            return True
        return bool(want) and _squash(stored.get("display")) == want
    return bool(want) and _squash(stored) == want


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _optional_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _optional_names(value: object) -> tuple[str, ...] | None:
    """A stored toolset list as a tuple of names; anything that is not a list is "not set"."""
    if not isinstance(value, list | tuple):
        return None
    return tuple(name for name in (_text(item) for item in value) if name)


def authored_updates(existing: Mapping[str, Any], spec: JobSpec) -> dict[str, Any]:
    """Return the authored fields of ``existing`` that differ from ``spec``.

    An absent optional key in a Hermes record means "not set", so it equals
    ``None`` (or an empty timezone) in the spec.
    """
    updates: dict[str, Any] = {}
    if not _schedule_matches(existing.get("schedule"), spec.schedule):
        updates["schedule"] = _squash(spec.schedule)
    if _text(existing.get("timezone")) != _text(spec.timezone):
        updates["timezone"] = _optional_text(spec.timezone)
    if _text(existing.get("deliver")) != _text(spec.deliver):
        updates["deliver"] = _text(spec.deliver)
    if _text(existing.get("prompt")) != _text(spec.prompt):
        updates["prompt"] = _text(spec.prompt)
    if _optional_text(existing.get("script")) != _optional_text(spec.script):
        updates["script"] = _optional_text(spec.script)
    if bool(existing.get("no_agent")) != bool(spec.no_agent):
        updates["no_agent"] = bool(spec.no_agent)
    if _optional_bool(existing.get("catch_up")) != spec.catch_up:
        updates["catch_up"] = spec.catch_up
    if _optional_int(existing.get("grace_minutes")) != spec.grace_minutes:
        updates["grace_minutes"] = spec.grace_minutes
    if _optional_names(existing.get("enabled_toolsets")) != spec.enabled_toolsets:
        # Hermes keeps an empty list as "no toolset" on create and on update.
        names = spec.enabled_toolsets
        updates["enabled_toolsets"] = None if names is None else list(names)
    return {key: updates[key] for key in AUTHORED_FIELDS if key in updates}


def _created_key(job: Mapping[str, Any]) -> tuple[float, str]:
    """Sort key: earliest ``created_at`` first, then the smallest id.

    A missing or unreadable creation time sorts last, so a well-formed record
    is preferred as the one to keep.
    """
    stamp = float("inf")
    raw = job.get("created_at")
    if isinstance(raw, str) and raw.strip():
        try:
            moment = datetime.fromisoformat(raw.strip())
        except ValueError:
            moment = None
        if moment is not None:
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=UTC)
            stamp = moment.timestamp()
    return (stamp, _text(job.get("id")))


def _is_paused(job: Mapping[str, Any]) -> bool:
    return job.get("enabled", True) is False or job.get("state") == "paused"


def _detail(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    cleaned = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in text)
    return cleaned[:MAX_DETAIL_CHARS]


def _emit(logger: RegistrationLogger | None, **fields: object) -> None:
    """Write one registration log line, if there is a logger."""
    if logger is None:
        return
    try:
        logger.emit(LOG_KIND, **fields)
    except Exception:
        # A broken or stricter logger must never stop registration.
        pass


class _Run:
    """Collects the outcome of one registration pass."""

    def __init__(self, logger: RegistrationLogger | None) -> None:
        self._logger = logger
        self.created: list[JobResult] = []
        self.updated: list[JobResult] = []
        self.unchanged: list[JobResult] = []
        self.removed: list[JobResult] = []
        self.errors: list[JobError] = []
        self.paused: list[str] = []

    def log(self, **fields: object) -> None:
        _emit(self._logger, **fields)

    def done(self, bucket: list[JobResult], action: str, result: JobResult) -> None:
        bucket.append(result)
        self.log(
            event="job",
            job=result.name,
            job_id=result.job_id,
            action=action,
            fields=list(result.fields),
        )

    def fail(self, name: str, stage: str, exc: BaseException, job_id: str = "") -> None:
        self.errors.append(
            JobError(
                name=name,
                stage=stage,
                error_type=type(exc).__name__,
                detail=_detail(exc),
                job_id=job_id,
            )
        )
        # The log line carries the exception type only, never its text.
        self.log(
            event="job",
            job=name,
            job_id=job_id,
            action="error",
            stage=stage,
            error_type=type(exc).__name__,
        )

    def report(self) -> RegistrationReport:
        return RegistrationReport(
            created=tuple(self.created),
            updated=tuple(self.updated),
            unchanged=tuple(self.unchanged),
            removed_duplicates=tuple(self.removed),
            errors=tuple(self.errors),
            paused=tuple(self.paused),
        )


def _valid_specs(specs: Sequence[JobSpec], run: _Run) -> list[JobSpec]:
    """Drop specs that cannot be registered safely and report each one."""
    accepted: list[JobSpec] = []
    seen: set[str] = set()
    for spec in specs:
        name = spec.name if isinstance(spec.name, str) else ""
        if not name or name != name.strip():
            run.fail(name or "?", "spec", ValueError("job name is empty or padded"))
        elif name in seen:
            run.fail(name, "spec", ValueError("job name appears twice in the requested set"))
        elif not _squash(spec.schedule):
            run.fail(name, "spec", ValueError("job schedule is empty"))
        else:
            seen.add(name)
            accepted.append(spec)
    return accepted


def _reconcile(api: CronApi, spec: JobSpec, matches: list[Mapping[str, Any]], run: _Run) -> None:
    if not matches:
        try:
            job_id = api.create_job(spec)
        except Exception as exc:
            run.fail(spec.name, "create", exc)
            return
        run.done(run.created, "created", JobResult(spec.name, str(job_id)))
        return

    usable = sorted((job for job in matches if _text(job.get("id"))), key=_created_key)
    if not usable:
        # A record with this name exists but cannot be addressed. Creating
        # another one would be a duplicate, so report and leave it.
        run.fail(spec.name, "match", ValueError("existing job has no usable id"))
        return

    keeper = usable[0]
    keeper_id = _text(keeper.get("id"))
    updates = authored_updates(keeper, spec)
    forbidden = SCHEDULER_OWNED_FIELDS.intersection(updates)
    if forbidden:  # unreachable unless AUTHORED_FIELDS is edited wrongly
        run.fail(spec.name, "update", ValueError("update names a scheduler-owned field"), keeper_id)
    elif updates:
        try:
            api.update_job(keeper_id, updates)
        except Exception as exc:
            run.fail(spec.name, "update", exc, keeper_id)
        else:
            run.done(run.updated, "updated", JobResult(spec.name, keeper_id, tuple(updates)))
    else:
        run.done(run.unchanged, "unchanged", JobResult(spec.name, keeper_id))
    if _is_paused(keeper):
        run.paused.append(spec.name)
        run.log(event="job", job=spec.name, job_id=keeper_id, action="paused_kept")

    # Duplicates are removed even when the update above failed: two live jobs
    # with one name mean two deliveries.
    for extra in usable[1:]:
        extra_id = _text(extra.get("id"))
        if extra_id == keeper_id:
            continue
        try:
            api.remove_job(extra_id)
        except Exception as exc:
            run.fail(spec.name, "remove", exc, extra_id)
        else:
            run.done(run.removed, "removed_duplicate", JobResult(spec.name, extra_id))


def register_jobs(
    api: CronApi,
    specs: Sequence[JobSpec],
    *,
    logger: RegistrationLogger | None = None,
) -> RegistrationReport:
    """Make the cron store hold exactly one job per requested name.

    Never raises. When the job list cannot be read nothing is created,
    because a blind create could add a duplicate.
    """
    run = _Run(logger)
    try:
        accepted = _valid_specs(specs, run)
        try:
            listed = api.list_jobs()
        except Exception as exc:
            run.fail(_LIST_NAME, "list", exc)
            accepted = []
            listed = []
        by_name: dict[str, list[Mapping[str, Any]]] = {}
        for job in listed if isinstance(listed, list) else []:
            if isinstance(job, Mapping) and isinstance(job.get("name"), str):
                by_name.setdefault(job["name"], []).append(job)
        for spec in accepted:
            try:
                _reconcile(api, spec, by_name.get(spec.name, []), run)
            except Exception as exc:
                run.fail(spec.name, "match", exc)
    except Exception as exc:
        run.fail(_LIST_NAME, "spec", exc)
    report = run.report()
    run.log(
        event="summary",
        outcome="ok" if report.ok else "errors",
        created=len(report.created),
        updated=len(report.updated),
        unchanged=len(report.unchanged),
        removed=len(report.removed_duplicates),
        errors=len(report.errors),
        paused=len(report.paused),
    )
    return report


class HermesCronApi:
    """``CronApi`` over the Hermes ``cron.jobs`` module.

    The module exists only inside the Hermes environment, so it is imported
    when a method is called. The cron store it uses is the one of the
    ``HERMES_HOME`` of the calling process. When the import fails every
    method raises ``RegistrationUnavailable``, which ``register_jobs``
    reports instead of raising.
    """

    MODULE_NAME = "cron.jobs"

    def _jobs(self) -> Any:
        try:
            return importlib.import_module(self.MODULE_NAME)
        except Exception as exc:
            raise RegistrationUnavailable(
                f"Hermes module {self.MODULE_NAME} cannot be imported ({type(exc).__name__})"
            ) from exc

    def list_jobs(self) -> list[dict[str, Any]]:
        jobs: Any = self._jobs().list_jobs(include_disabled=True)
        return [dict(job) for job in jobs if isinstance(job, Mapping)]

    def create_job(self, spec: JobSpec) -> str:
        record: Any = self._jobs().create_job(
            prompt=spec.prompt,
            schedule=spec.schedule,
            name=spec.name,
            deliver=spec.deliver,
            script=spec.script,
            no_agent=spec.no_agent,
            catch_up=spec.catch_up,
            timezone=spec.timezone or None,
            grace_minutes=spec.grace_minutes,
            enabled_toolsets=(
                None if spec.enabled_toolsets is None else list(spec.enabled_toolsets)
            ),
        )
        job_id = record.get("id") if isinstance(record, Mapping) else None
        if not isinstance(job_id, str) or not job_id:
            raise RegistrationUnavailable("Hermes create_job returned no job id")
        return job_id

    def update_job(self, job_id: str, updates: Mapping[str, Any]) -> None:
        # Hermes update_job normalises its argument in place: pass a copy.
        if self._jobs().update_job(job_id, dict(updates)) is None:
            raise LookupError("cron job to update was not found")

    def remove_job(self, job_id: str) -> None:
        # Hermes returns False when the job is already gone, which is the
        # state this call wants, so it is not an error.
        self._jobs().remove_job(job_id)


def register_default_jobs(
    *,
    env: Mapping[str, str] | None = None,
    timezone: str = "",
    logger: RegistrationLogger | None = None,
) -> RegistrationReport:
    """Register the three proactive jobs in the real Hermes store. Never raises.

    The settings are read from ``env`` (default: the process environment) now; a
    non-empty ``timezone`` takes the place of A3_TIMEZONE unless the zone database does
    not know it. Every run logs which delivery target the jobs use, the owner chat or
    the home channel (never the chat id), and once the settings that fell back to their
    defaults.
    """
    settings = JobSettings.from_env(os.environ if env is None else env, timezone=timezone)
    _emit(logger, event="delivery_target", mode=settings.delivery_mode)
    if settings.problems:
        _emit(logger, event="settings", problems=list(settings.problems))
    return register_jobs(HermesCronApi(), default_job_specs(settings), logger=logger)
