"""The step model of the deploy and teardown scripts, and the executor that prints or runs it.

Dry run, the default, prints every command with the project as given and runs nothing. A live run
runs the steps in order. The deploy stops at the first failure; the teardown keeps going, so that
one failed deletion never leaves the other resources running, and reports every failure at the end.
A failure is a StepError, a transport error of an HTTP call or an operating-system error, caught per
step and kept in the journal. A step whose resource already exists is skipped, so a deploy that
stopped half way can be run again. A deletion is skipped only when gcloud itself answers its check
that the resource does not exist; a check that did not run is a failure of its own. Generated
secret values stay in memory: they travel on standard input and are never printed or written to
the journal.
"""

from __future__ import annotations

import base64
import binascii
import re
import secrets
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, TextIO

import httpx

from . import commands, names
from .commands import Argv
from .evidence import SCHEMA, CredentialShapeError, Redactor, utc_now, write_result
from .runner import Outcome, Runner, shown

# Commands that need the built image name it with this placeholder, filled after the build.
IMAGE_REF = "{image}"
IMAGE_LEGEND = f"{IMAGE_REF} stands for the digest reference that the build step reports."


class StepError(RuntimeError):
    """A live step failed. The message names the step and the cause, never a secret value."""


# The errors that end one step; anything else is a defect of the script and propagates.
STEP_FAILURES = (StepError, httpx.HTTPError, OSError)


def default_http_client() -> httpx.Client:
    return httpx.Client(timeout=30.0)


@dataclass
class Context:
    runner: Runner
    out: TextIO
    live: bool
    http_factory: Callable[[], httpx.Client] = default_http_client
    sleep: Callable[[float], None] = time.sleep
    values: dict[str, str] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict, repr=False)
    journal: list[dict[str, object]] = field(default_factory=list)
    steps_total: int = 0
    steps_attempted: int = 0
    failures: list[dict[str, str]] = field(default_factory=list)
    finished: bool = False  # the executor reached the end of the plan

    def say(self, line: str = "") -> None:
        print(line, file=self.out, flush=True)

    def resolve(self, argv: Argv) -> Argv:
        image = self.values.get("image")
        if image is None:
            return argv
        return tuple(argument.replace(IMAGE_REF, image) for argument in argv)

    def note(self, title: str, status: str, command: Argv | None = None, seconds: float | None = None) -> None:
        entry: dict[str, object] = {"step": title, "status": status, "at_utc": utc_now()}
        if command is not None:
            entry["command"] = shown(command)
        if seconds is not None:
            entry["seconds"] = round(seconds, 1)
        self.journal.append(entry)


class Step(Protocol):
    @property
    def title(self) -> str: ...

    def show(self, ctx: Context) -> None: ...

    def apply(self, ctx: Context) -> None: ...


@dataclass(frozen=True)
class Command:
    """One gcloud (or uv) command, optionally skipped when its resource already exists."""

    title: str
    argv: Argv
    exists: Argv | None = None  # a read-only command whose success means the resource is there
    expect: str | None = None  # the standard output the command must print
    capture: str | None = None  # keep the standard output under this name for later steps
    # When the command fails and its standard error names one of these markers, the hint is added
    # to the message, so that the cause is plain from the record.
    hint_markers: tuple[str, ...] = ()
    hint: str = ""

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        if self.exists is not None:
            ctx.say(f"#   skipped when this succeeds: {shown(self.exists)}")
        if self.expect is not None:
            ctx.say(f"#   stops unless it prints: {self.expect}")
        ctx.say(shown(self.argv))

    def _failure(self, returncode: int, tail: str) -> str:
        message = f"{self.title}: exit status {returncode}\n{tail}"
        lowered = tail.lower()
        if self.hint and any(marker.lower() in lowered for marker in self.hint_markers):
            message += f"\nHint: {self.hint}"
        return message

    def apply(self, ctx: Context) -> None:
        if self.exists is not None and ctx.runner.run(self.exists).ok:
            ctx.say(f"skip: {self.title} (it exists)")
            ctx.note(self.title, "exists", self.exists)
            return
        argv = ctx.resolve(self.argv)
        ctx.say(f"run: {self.title}")
        started = time.monotonic()
        outcome = ctx.runner.run(argv)
        seconds = time.monotonic() - started
        if not outcome.ok:
            ctx.note(self.title, f"failed with exit status {outcome.returncode}", argv, seconds)
            raise StepError(self._failure(outcome.returncode, outcome.error_tail()))
        output = outcome.stdout.strip()
        if self.expect is not None and output != self.expect:
            ctx.note(self.title, "unexpected output", argv, seconds)
            raise StepError(f"{self.title}: expected the output {self.expect!r}, got {output!r}")
        if self.capture is not None:
            if not output:
                raise StepError(f"{self.title}: printed nothing to keep as {self.capture}")
            ctx.values[self.capture] = output
        ctx.note(self.title, "done", argv, seconds)


# gcloud names the command that failed on its error line: "ERROR: (gcloud.run.jobs.describe) ...".
_GCLOUD_ERROR = re.compile(r"^ERROR: \((gcloud(?:\.[\w-]+)+)\) (.*)$", re.MULTILINE)
# The forms in which gcloud's describe commands say that the resource does not exist.
_NOT_FOUND = re.compile(
    r"\bNOT_FOUND\b|\bHTTPError 404\b|\bnot found: 404\b|\bdoes not exist\b|\bcannot find\b", re.IGNORECASE
)
# A refusal in the same answer leaves it open whether the resource exists ("not found or permission
# denied"), so such an answer proves nothing.
_REFUSED = re.compile(
    r"\bPERMISSION_DENIED\b|\bUNAUTHENTICATED\b|\bHTTPError 40[13]\b|permission denied|\bforbidden\b"
    r"|not authorized|\bunauthorized\b",
    re.IGNORECASE,
)


def describe_command_path(check: Argv) -> str | None:
    """The command path that gcloud names on the error line of a describe command, such as
    gcloud.run.jobs.describe, or None when the check is no gcloud describe command."""
    if check[:1] != ("gcloud",) or "describe" not in check:
        return None
    return ".".join(check[: check.index("describe") + 1])


def reports_absence(check: Argv, outcome: Outcome) -> bool:
    """Whether gcloud itself answered the check that its resource does not exist: the check ran to
    its end and failed, and gcloud's error line for this very describe command gives a not-found
    answer without a refusal. Anything else proves nothing: a check that did not run (gcloud
    missing, not executable or stopped by the time limit), the runner's own message, the words of
    another command or another tool, or a permission or transient error."""
    path = describe_command_path(check)
    if path is None or outcome.ok or not outcome.ran:
        return False
    return any(
        named == path and _NOT_FOUND.search(message) is not None and _REFUSED.search(message) is None
        for named, message in _GCLOUD_ERROR.findall(outcome.stderr)
    )


@dataclass(frozen=True)
class Delete:
    """One deletion of the teardown. It is skipped only when gcloud answers its read-only check that
    the resource does not exist. Any other failed check is no proof of absence, so the deletion is
    tried and its own error reported; a check that did not run at all is also reported as a failure
    of the step, whatever the deletion did, because nothing was learned from it."""

    title: str
    argv: Argv
    present: Argv  # a read-only gcloud describe command that succeeds while the resource exists

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        ctx.say(
            f"#   skipped only when gcloud answers this check that the resource does not exist: {shown(self.present)}"
        )
        ctx.say(shown(self.argv))

    def apply(self, ctx: Context) -> None:
        check = ctx.runner.run(self.present)
        if reports_absence(self.present, check):
            ctx.say(f"skip: {self.title} (already gone)")
            ctx.note(self.title, "already gone", self.present)
            return
        problems: list[str] = []
        if not check.ran:
            ctx.say(f"warning: the check did not run (exit status {check.returncode}): {self.title}")
            ctx.note(self.title, f"check did not run (exit status {check.returncode})", self.present)
            problems.append(f"the check did not run (exit status {check.returncode})\n{check.error_tail()}")
        ctx.say(f"run: {self.title}")
        started = time.monotonic()
        outcome = ctx.runner.run(self.argv)
        seconds = time.monotonic() - started
        if outcome.ok:
            ctx.note(self.title, "deleted", self.argv, seconds)
            if problems:
                problems.append("the deletion ran and succeeded")
        else:
            ctx.note(self.title, f"failed with exit status {outcome.returncode}", self.argv, seconds)
            label = "the deletion failed with exit status" if problems else "exit status"
            problems.append(f"{label} {outcome.returncode}\n{outcome.error_tail()}")
        if problems:
            raise StepError(f"{self.title}: " + "\n".join(problems))


def generate_secret() -> str:
    """A random password of 43 URL-safe characters."""
    return secrets.token_urlsafe(32)


def decode_secret_payload(printed: str) -> str:
    """Decodes the URL-safe base64 that `gcloud secrets versions access --format=get(payload.data)` prints."""
    text = printed.strip()
    try:
        padded = text + "=" * (-len(text) % 4)
        return base64.b64decode(padded, altchars=b"-_", validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as error:
        raise StepError("the secret payload could not be decoded") from error


@dataclass(frozen=True)
class EnsureSecret:
    """Creates a secret with a generated value unless it exists. The value never leaves memory."""

    title: str
    project: str
    secret: str
    keep_as: str | None = None  # also keep the value in memory under this key for a later step

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        ctx.say(f"#   skipped when this succeeds: {shown(commands.secret_exists(self.project, self.secret))}")
        ctx.say("#   the value is generated in memory and passed on standard input; it is never shown")
        ctx.say(shown(commands.create_secret(self.project, self.secret)))
        if self.keep_as is not None:
            reading = shown(commands.access_secret(self.project, self.secret))
            ctx.say(f"#   when the secret exists, its value is read into memory instead: {reading}")

    def apply(self, ctx: Context) -> None:
        if ctx.runner.run(commands.secret_exists(self.project, self.secret)).ok:
            if self.keep_as is not None:
                ctx.secrets[self.keep_as] = self._read(ctx)
            ctx.say(f"skip: {self.title} (it exists)")
            ctx.note(self.title, "exists")
            return
        value = generate_secret()
        argv = commands.create_secret(self.project, self.secret)
        ctx.say(f"run: {self.title}")
        outcome = ctx.runner.run(argv, stdin=value)
        if not outcome.ok:
            ctx.note(self.title, f"failed with exit status {outcome.returncode}", argv)
            raise StepError(f"{self.title}: exit status {outcome.returncode}\n{outcome.error_tail()}")
        if self.keep_as is not None:
            ctx.secrets[self.keep_as] = value
        ctx.note(self.title, "created", argv)

    def _read(self, ctx: Context) -> str:
        outcome = ctx.runner.run(commands.access_secret(self.project, self.secret))
        if not outcome.ok:
            raise StepError(f"{self.title}: the existing secret could not be read (exit status {outcome.returncode})")
        value = decode_secret_payload(outcome.stdout)
        if not value:
            raise StepError(f"{self.title}: the existing secret is empty")
        return value


PROJECT_NUMBER_STEP = "Read the project number (read only; the record redacts it)"


def read_project_number(ctx: Context, project: str) -> str:
    """The project number, which gcloud error messages and service URLs can carry; raises StepError."""
    argv = commands.project_number(project)
    outcome = ctx.runner.run(argv)
    number = outcome.stdout.strip()
    if not outcome.ok or not number.isdigit():
        ctx.note(PROJECT_NUMBER_STEP, f"failed with exit status {outcome.returncode}", argv)
        raise StepError(f"{PROJECT_NUMBER_STEP}: exit status {outcome.returncode}\n{outcome.error_tail()}")
    ctx.note(PROJECT_NUMBER_STEP, "done", argv)
    return number


def write_journal(path: Path, record: Mapping[str, object], redactor: Redactor) -> bool:
    """Writes the record; reports on standard error and returns False when it could not."""
    try:
        write_result(path, record, redactor)
    except (CredentialShapeError, OSError) as error:
        print(f"record not written: {type(error).__name__}: {error}", file=sys.stderr)
        return False
    return True


def journal_record(kind: str, ctx: Context, status: int, error: str | None = None) -> dict[str, object]:
    """The journal of a live run as a record for evidence.write_result, which redacts it.

    It is complete only when the executor reached the end of the plan; a run that stopped early,
    was interrupted or failed before its first step is marked incomplete, with the reason."""
    record: dict[str, object] = {
        "schema": SCHEMA,
        "kind": kind,
        "region": names.REGION,
        "exit_status": status,
        "complete": ctx.finished and error is None,
        "steps_total": ctx.steps_total,
        "steps_attempted": ctx.steps_attempted,
        "failures": list(ctx.failures),
        "steps": ctx.journal,
        "written_at_utc": utc_now(),
    }
    if error is not None:
        record["error"] = error
    return record


# The reason an unexpected error gives for stopping a run is kept to this many characters.
STOP_REASON_LIMIT = 300


def stop_reason(error: BaseException, redactor: Redactor) -> str:
    """Why an unexpected error stopped a run, for its record: redacted first and only then cut to
    STOP_REASON_LIMIT characters, so that an identifier across the cut is replaced whole."""
    return redactor.excerpt(f"{type(error).__name__}: {error}", STOP_REASON_LIMIT)


def _describe(step: Step, error: Exception) -> str:
    if isinstance(error, StepError):
        return str(error)
    return f"{step.title}: {type(error).__name__}: {error}"


def execute(steps: Sequence[Step], ctx: Context, notes: Sequence[str] = (), *, keep_going: bool = False) -> int:
    """Prints the steps (dry run) or runs them (live). Returns the exit status for the script.

    Live, a failed step stops the run, or with keep_going is recorded and the next step runs; the
    status is 1 when any step failed."""
    ctx.steps_total = len(steps)
    if not ctx.live:
        ctx.say("Dry run: nothing below is run. Add --live to act.")
        for note in notes:
            ctx.say(f"# {note}")
        for step in steps:
            step.show(ctx)
        ctx.finished = True
        return 0
    for step in steps:
        ctx.steps_attempted += 1
        try:
            step.apply(ctx)
        except STEP_FAILURES as error:
            message = _describe(step, error)
            ctx.failures.append({"step": step.title, "error": message})
            status = "failed" if keep_going else "stopped"
            ctx.say(f"{status}: {message}")
            ctx.journal.append({"step": step.title, "status": status, "error": message, "at_utc": utc_now()})
            if not keep_going:
                return 1
    ctx.finished = True
    if ctx.failures:
        ctx.say(f"{len(ctx.failures)} of {len(steps)} steps failed:")
        for failure in ctx.failures:
            ctx.say(f"  failed: {failure['step']}")
        return 1
    ctx.say("All steps done.")
    return 0
