# Adapted from https://github.com/NousResearch/hermes-agent/blob/v0.22.7/cron/jobs.py - the adapter calls mirror that module's create_job, update_job, remove_job and list_jobs.
# ruff: noqa: E501 - only the attribution line above is long; its wording is fixed.
"""Idempotent registration of the assistant's cron jobs.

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

The job set in ``default_job_specs`` is PROVISIONAL. Its schedules and prompts
are placeholders until milestone M6 supplies the real proactive jobs; only the
three names are fixed here.
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

REQUIRED_JOB_NAMES: tuple[str, ...] = ("a3-briefing", "a3-recap", "a3-watcher")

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
    the job inherits the profile timezone.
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


def default_job_specs(timezone: str = "America/Los_Angeles") -> tuple[JobSpec, ...]:
    """The three required jobs with PROVISIONAL schedules and prompts.

    Provisional until milestone M6: the schedules (briefing 08:00, recap
    18:00, watcher every 5 minutes), the delivery targets and above all the
    prompts are placeholders. M6 replaces them with the real job definitions;
    because registration updates in place by name, the job ids survive that
    change.
    """

    def placeholder(what: str) -> str:
        return (
            f"Provisional placeholder for the {what} job. "
            "The M6 milestone supplies the real prompt."
        )

    return (
        JobSpec(
            name="a3-briefing",
            schedule="0 8 * * *",
            timezone=timezone,
            deliver="telegram",
            prompt=placeholder("morning briefing"),
        ),
        JobSpec(
            name="a3-recap",
            schedule="0 18 * * *",
            timezone=timezone,
            deliver="telegram",
            prompt=placeholder("evening recap"),
        ),
        JobSpec(
            name="a3-watcher",
            schedule="*/5 * * * *",
            timezone=timezone,
            deliver="local",
            prompt=placeholder("calendar and mailbox watcher"),
        ),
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
        if self._logger is None:
            return
        try:
            self._logger.emit(LOG_KIND, **fields)
        except Exception:
            # A broken or stricter logger must never stop registration.
            pass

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
    timezone: str = "America/Los_Angeles",
    logger: RegistrationLogger | None = None,
) -> RegistrationReport:
    """Register the provisional default job set in the real Hermes store."""
    return register_jobs(HermesCronApi(), default_job_specs(timezone), logger=logger)
