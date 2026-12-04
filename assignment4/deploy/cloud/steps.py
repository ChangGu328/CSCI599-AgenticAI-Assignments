"""The step model of the deploy and teardown, and the executor that prints or runs it.

Adapted from the M1 spike. A dry run, the default, prints every command with the project as given
and the placeholders of commands.py, and runs nothing. A live run runs the steps in order: the deploy
stops at the first failure, the teardown keeps going and reports every failure at the end. A step
whose resource exists is skipped, so a deploy that stopped can be run again. A deletion is skipped
only when gcloud itself answers its check that the resource does not exist. No command runs while a
placeholder is unfilled. Generated secret values stay in memory: they travel on standard input and
are never printed or written to the journal.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Protocol, TextIO

from deploy import build_context, local_secrets

from . import commands, names
from .commands import Argv
from .records import SCHEMA, CredentialShapeError, Redactor, utc_now, write_record
from .runner import Outcome, Runner, shown

PLACEHOLDER = re.compile(r"\{(?:image|digest|url):[a-z]+\}|\{build-id\}|\{project-number\}")
PLACEHOLDER_LEGEND = (
    "{image:<name>} is the digest reference and {digest:<name>} the sha256 digest of a built image; "
    "{url:<service>} is a service URL; {build-id} is the content digest of the staged images; "
    "{project-number} is the project number. A live run fills each one before the command runs."
)


class StepError(RuntimeError):
    """A live step failed. The message names the step and the cause, never a secret value."""


STEP_FAILURES = (StepError, OSError)


class Http(Protocol):
    def request(
        self, method: str, url: str, headers: Mapping[str, str], body: Mapping[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]: ...


class UrllibHttp:
    """JSON over HTTPS with the standard library; transport errors raise OSError (URLError is one)."""

    def __init__(self, timeout: float = 30.0) -> None:
        self.timeout = timeout

    def request(
        self, method: str, url: str, headers: Mapping[str, str], body: Mapping[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(url, data=data, method=method, headers=dict(headers))
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return int(response.status), _json_object(response.read())
        except urllib.error.HTTPError as error:
            return int(error.code), _json_object(error.read())


def _json_object(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


@dataclass
class Context:
    runner: Runner
    out: TextIO
    live: bool
    http: Http = field(default_factory=UrllibHttp)
    sleep: Callable[[float], None] = time.sleep
    root: Path = build_context.ASSIGNMENT_DIR
    values: dict[str, str] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict, repr=False)
    journal: list[dict[str, object]] = field(default_factory=list)
    steps_total: int = 0
    steps_attempted: int = 0
    failures: list[dict[str, str]] = field(default_factory=list)
    finished: bool = False

    def say(self, line: str = "") -> None:
        print(line, file=self.out, flush=True)

    def keep(self, key: str, value: str) -> None:
        """Keeps a value for later steps; a digest reference also yields its digest."""
        self.values[key] = value
        if key.startswith("image:") and "@" in value:
            self.values["digest:" + key.removeprefix("image:")] = value.split("@", 1)[1]

    def resolve(self, argv: Argv) -> Argv:
        """The command with every placeholder filled; StepError when one has no value yet."""

        def fill(match: re.Match[str]) -> str:
            key = match.group(0)[1:-1]
            if key not in self.values:
                raise StepError(f"the value of {match.group(0)} is not known yet")
            return self.values[key]

        return tuple(PLACEHOLDER.sub(fill, argument) for argument in argv)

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
    """One command, optionally skipped when its resource already exists."""

    title: str
    argv: Argv
    exists: Argv | None = None  # a read-only command whose success means the resource is there
    expect: str | None = None  # the standard output the command must print
    require_output: str | None = None  # stop with this message when the command prints nothing
    capture: str | None = None  # keep the standard output under this name for later steps
    hint_markers: tuple[str, ...] = ()
    hint: str = ""

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        if self.exists is not None:
            ctx.say(f"#   skipped when this succeeds: {shown(self.exists)}")
        if self.expect is not None:
            ctx.say(f"#   stops unless it prints: {self.expect}")
        if self.require_output is not None:
            ctx.say(f"#   stops when it prints nothing: {self.require_output}")
        if self.capture is not None:
            ctx.say(f"#   its output becomes {{{self.capture}}}")
        ctx.say(shown(self.argv))

    def _failure(self, returncode: int, tail: str) -> str:
        message = f"{self.title}: exit status {returncode}\n{tail}"
        if self.hint and any(marker.lower() in tail.lower() for marker in self.hint_markers):
            message += f"\nHint: {self.hint}"
        return message

    def apply(self, ctx: Context) -> None:
        if self.exists is not None and ctx.runner.run(ctx.resolve(self.exists)).ok:
            ctx.say(f"skip: {self.title} (it exists)")
            ctx.note(self.title, "exists", ctx.resolve(self.exists))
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
        if self.require_output is not None and not output:
            ctx.note(self.title, "printed nothing", argv, seconds)
            raise StepError(f"{self.title}: {self.require_output}")
        if self.capture is not None:
            if not output:
                raise StepError(f"{self.title}: printed nothing to keep as {self.capture}")
            ctx.keep(self.capture, output)
        ctx.note(self.title, "done", argv, seconds)


# gcloud names the command that failed on its error line: "ERROR: (gcloud.run.jobs.describe) ...".
_GCLOUD_ERROR = re.compile(r"^ERROR: \((gcloud(?:\.[\w-]+)+)\) (.*)$", re.MULTILINE)
_NOT_FOUND = re.compile(
    r"\bNOT_FOUND\b|\bHTTPError 404\b|\bnot found: 404\b|\bdoes not exist\b|\bcannot find\b",
    re.IGNORECASE,
)
_REFUSED = re.compile(
    r"\bPERMISSION_DENIED\b|\bUNAUTHENTICATED\b|\bHTTPError 40[13]\b|permission denied|\bforbidden\b"
    r"|not authorized|\bunauthorized\b",
    re.IGNORECASE,
)


def describe_command_path(check: Argv) -> str | None:
    """The command path gcloud names on the error line of a describe command, or None."""
    if check[:1] != ("gcloud",) or "describe" not in check:
        return None
    return ".".join(check[: check.index("describe") + 1])


def reports_absence(check: Argv, outcome: Outcome) -> bool:
    """Whether gcloud itself answered the check that its resource does not exist: the check ran to
    its end and failed, and gcloud's error line for this very describe command gives a not-found
    answer without a refusal. Anything else proves nothing."""
    path = describe_command_path(check)
    if path is None or outcome.ok or not outcome.ran:
        return False
    return any(
        named == path and _NOT_FOUND.search(message) is not None and _REFUSED.search(message) is None
        for named, message in _GCLOUD_ERROR.findall(outcome.stderr)
    )


@dataclass(frozen=True)
class Delete:
    """One deletion of the teardown, skipped only when gcloud answers its check that the resource
    does not exist; a check that did not run is reported as a failure of the step."""

    title: str
    argv: Argv
    present: Argv  # a read-only gcloud describe command that succeeds while the resource exists

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        ctx.say(f"#   skipped only when gcloud answers this check that it does not exist: {shown(self.present)}")
        ctx.say(shown(self.argv))

    def apply(self, ctx: Context) -> None:
        present, argv = ctx.resolve(self.present), ctx.resolve(self.argv)
        check = ctx.runner.run(present)
        if reports_absence(present, check):
            ctx.say(f"skip: {self.title} (already gone)")
            ctx.note(self.title, "already gone", present)
            return
        problems: list[str] = []
        if not check.ran:
            ctx.note(self.title, f"check did not run (exit status {check.returncode})", present)
            problems.append(f"the check did not run (exit status {check.returncode})\n{check.error_tail()}")
        ctx.say(f"run: {self.title}")
        started = time.monotonic()
        outcome = ctx.runner.run(argv)
        seconds = time.monotonic() - started
        if outcome.ok:
            ctx.note(self.title, "deleted", argv, seconds)
            if problems:
                problems.append("the deletion ran and succeeded")
        else:
            ctx.note(self.title, f"failed with exit status {outcome.returncode}", argv, seconds)
            problems.append(f"exit status {outcome.returncode}\n{outcome.error_tail()}")
        if problems:
            raise StepError(f"{self.title}: " + "\n".join(problems))


def generate_secret() -> str:
    """A random value of 43 URL-safe characters."""
    return secrets.token_urlsafe(32)


TOKEN_VARIABLE_PREFIX = "A4_VENDOR_TOKEN_"
# The vendor codes that desk and counterparty accept (src/desk/vendors/peer.py, src/counterparty/tokens.py).
VENDOR_CODE = re.compile(r"[A-Z][A-Z0-9]{0,15}", re.ASCII)
VENDOR_TOKENS_CONTENT = (
    f"one A4_VENDOR_TOKEN_<vendor code>=<random token> line per vendor of the {names.WORLD} world "
    "(the format of the Compose token file)"
)


def vendor_token_file(root: Path, world: str = names.WORLD) -> str:
    """The value of the vendor token secret: one A4_VENDOR_TOKEN_<vendor code>=<token> line per vendor of the
    world's erp.vendors table, in the format of the Compose token file (deploy/local_secrets.py), each token
    a random value of its own. Raises StepError, naming no value, when the vendor codes cannot be read."""
    table = root / "evals" / "worlds" / world / "tables" / "erp.vendors.jsonl"
    try:
        codes = local_secrets.vendor_codes(table)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise StepError(f"the vendor codes of the {world} world could not be read: {type(error).__name__}") from None
    if not codes:
        raise StepError(f"the {world} world names no vendor")
    malformed = sorted(code for code in codes if not VENDOR_CODE.fullmatch(code))
    if malformed:
        raise StepError(f"the {world} world names vendor codes that no token variable can carry: {malformed}")
    return "".join(f"{TOKEN_VARIABLE_PREFIX}{code}={generate_secret()}\n" for code in codes)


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
    # builds the value from the assignment directory (vendor_token_file); None: one random value (generate_secret)
    build: Callable[[Path], str] | None = None
    content: str = ""  # what a built value holds, for the dry run; never a value

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        ctx.say(f"#   skipped when this succeeds: {shown(commands.secret_exists(self.project, self.secret))}")
        ctx.say("#   the value is generated in memory and passed on standard input; it is never shown")
        if self.content:
            ctx.say(f"#   the value holds {self.content}")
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
        value = generate_secret() if self.build is None else self.build(ctx.root)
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


@dataclass(frozen=True)
class StageImages:
    """Stages the build contexts (deploy/build_context.py) and keeps their build identifier."""

    title: str
    images: tuple[str, ...]
    build_root: PurePosixPath = build_context.BUILD_ROOT

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        for image in self.images:
            # models/ holds the pinned embedding weights in the desk image and only a manifest elsewhere.
            ctx.say(
                f"#   refills {(self.build_root / image).as_posix()} "
                "(Dockerfile, launch.sh, requirements.txt, models, src)"
            )
        ctx.say("#   its build identifier becomes {build-id}; the requirements come from:")
        ctx.say(shown(build_context.export_command(self.build_root / build_context.REQUIREMENTS)))

    def apply(self, ctx: Context) -> None:
        def export(argv: tuple[str, ...]) -> None:
            outcome = ctx.runner.run(argv)
            if not outcome.ok:
                raise StepError(f"uv export failed with exit status {outcome.returncode}\n{outcome.error_tail()}")

        ctx.say(f"run: {self.title}")
        try:
            staged = build_context.stage_images(ctx.root, self.images, export, self.build_root)
        except build_context.StagingError as error:
            raise StepError(f"{self.title}: {error}") from None
        ctx.keep("build-id", staged.build_id)
        ctx.note(self.title, f"staged {', '.join(image.service for image in staged.images)} as {staged.build_id}")


PROJECT_NUMBER_STEP = "Read the project number (read only; the record redacts it)"


def read_project_number(ctx: Context, project: str) -> str:
    """The project number, kept as {project-number}; raises StepError when it cannot be read."""
    argv = commands.project_number(project)
    outcome = ctx.runner.run(argv)
    number = outcome.stdout.strip()
    if not outcome.ok or not number.isdigit():
        ctx.note(PROJECT_NUMBER_STEP, f"failed with exit status {outcome.returncode}", argv)
        raise StepError(f"{PROJECT_NUMBER_STEP}: exit status {outcome.returncode}\n{outcome.error_tail()}")
    ctx.keep("project-number", number)
    ctx.note(PROJECT_NUMBER_STEP, "done", argv)
    return number


def write_journal(path: Path, record: Mapping[str, object], redactor: Redactor) -> bool:
    try:
        write_record(path, record, redactor)
    except (CredentialShapeError, OSError) as error:
        print(f"record not written: {type(error).__name__}: {error}", file=sys.stderr)
        return False
    return True


def journal_record(kind: str, ctx: Context, status: int, error: str | None = None) -> dict[str, object]:
    """The journal of a live run as a record; complete only when the executor reached the end."""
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


STOP_REASON_LIMIT = 300


def stop_reason(error: BaseException, redactor: Redactor) -> str:
    return redactor.excerpt(f"{type(error).__name__}: {error}", STOP_REASON_LIMIT)


def _describe(step: Step, error: Exception) -> str:
    if isinstance(error, StepError):
        return str(error)
    return f"{step.title}: {type(error).__name__}: {error}"


def execute(steps: Sequence[Step], ctx: Context, notes: Sequence[str] = (), *, keep_going: bool = False) -> int:
    """Prints the steps (dry run) or runs them (live). Returns the exit status for the script."""
    ctx.steps_total = len(steps)
    if not ctx.live:
        ctx.say("Dry run: nothing below is run. Add --live to act.")
        for note in (*notes, PLACEHOLDER_LEGEND):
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
