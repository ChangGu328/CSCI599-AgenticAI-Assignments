"""Shared helpers of the M8 deployed-acceptance tools (``scripts/m8_*.py``).

M8 runs every acceptance check on the deployed instance ``csci599-a3`` (TEST_PLAN
Sections 9 and 12 to 16). The tools that drive it share this module:

- ``Settings``: the instance, region, project, public URL and output directory, read
  from the command line and the environment. The API server key and the operator key
  are read from environment variables only (``M8_API_KEY``, ``M8_OPERATOR_KEY``), are
  never printed, never written to a file and never passed as a command argument.
- ``Runner``: runs one external command (``gcloud``, a laptop command) or, in DRY_RUN
  mode, records the command it would run and runs nothing. DRY_RUN is the default of
  every M8 tool; a live run needs ``--live`` and a ``--confirm`` value equal to the
  target, and is refused when the environment sets ``DRY_RUN=1``.
- ``HttpClient``: one HTTP request with a timeout (``/health``, the chat API, the
  run-now operator endpoint). The authorization header is never recorded.
- ``Recorder``: one JSON line per step, with its UTC time, in the output directory
  (default ``.artifacts/m8/``, which Git ignores). Step records hold no key and no
  authorization header; replies are stored only by the tools that need them, and every
  stored text passes through ``redact`` first.
- ``gcloud`` command builders with value-free output formats (AGENTS.md: read deployed
  configuration only with formats that exclude values, and run read-only queries with
  ``--quiet``).

Waiting. ``tests/test_no_sleep_polling.py`` scans ``scripts/`` for any ``sleep``, timed
``wait`` or timed ``select`` that runs once per loop iteration. These tools never wait
inside a loop: a waiting step is either one straight-line pause before one observation
(``settle``, which calls ``Clock.sleep`` and is never called from a loop), an
operator-paced prompt (``wait_for_operator``, which blocks on the operator's input),
or a blocking ``gcloud`` operation. A repeated drill is run by the procedure, one
invocation per cycle.

Interfaces. The instance interface (the ``/health`` fields, the chat and operator
endpoints, the restart switch object, the secret and log names) is the M7 design as
relayed to the M8 preparation (ADR 0070, not merged when this was written). Each value
that ADR 0070 may still change is a named constant here, and every tool reports it in
its plan, so a difference shows before a live run.

Standard library only. Runs under the system ``python3`` (3.13 or newer).
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT_DIR = ROOT / ".artifacts" / "m8"

# --- the deployed instance (M7 design, ADR 0070) ------------------------------------------

INSTANCE = "csci599-a3"
REGION = "us-west2"
RUNTIME_IDENTITY = "csci599-a3-runtime"
SECRET_PREFIX = "csci599-a3-"
RESTART_SWITCH_OBJECT = "control/restart-cadence.json"
HEALTH_PATH = "/health"
CHAT_PATH = "/v1/chat/completions"
RUN_NOW_PATH = "/operator/run-now"
JOB_BRIEFING = "a3-briefing"
JOB_RECAP = "a3-recap"
# The dependency fields of /health, each an object with a "status".
DEPENDENCIES: tuple[str, ...] = (
    "local_model",
    "tailscale",
    "cloud_signin",
    "cloud_model",
    "cloud_fallback",
    "google",
    "telegram",
    "bucket",
    "snapshot",
    "secrets",
)
# Status words read as healthy. Any other value, or a missing field, counts as marked.
HEALTHY_STATUSES = frozenset({"ok", "healthy", "up", "available"})
# Lifecycle log kinds of the instance (JSON lines with "kind" and "bootId").
KIND_DEPENDENCY_STATE = "dependency_state"
KIND_PLANNED_RESTART = "planned_restart"
KIND_BOOT_COMPLETE = "boot_complete"
KIND_ISOLATION_REPORT = "isolation_report"
KIND_VERSION = "version"
KIND_SHUTDOWN_COMPLETE = "shutdown_complete"
LIFECYCLE_KINDS: tuple[str, ...] = (
    KIND_DEPENDENCY_STATE,
    KIND_PLANNED_RESTART,
    KIND_BOOT_COMPLETE,
    KIND_ISOLATION_REPORT,
    KIND_VERSION,
    KIND_SHUTDOWN_COMPLETE,
)
# Routing log kinds of the routing proxy (src/a3_router/logs.py).
ROUTING_KINDS: tuple[str, ...] = ("route_decision", "model_call", "route_result")

# --- environment variables ----------------------------------------------------------------

ENV_DRY_RUN = "DRY_RUN"
ENV_API_KEY = "M8_API_KEY"
ENV_OPERATOR_KEY = "M8_OPERATOR_KEY"
ENV_BASE_URL = "M8_BASE_URL"
ENV_PROJECT = "M8_PROJECT"
ENV_BUCKET = "M8_BUCKET"
ENV_CHAT_MODEL = "M8_CHAT_MODEL"
ENV_LOG_FILTER = "M8_LOG_FILTER"
DEFAULT_CHAT_MODEL = "hermes-agent"

# Text printed in a plan where a value is only known at run time.
RUN_TIME = "<recorded at run time>"
REDACTED = "[redacted]"
UNKNOWN = "unknown"

PASS = "pass"
FAIL = "fail"
REVIEW = "needs_review"
SKIPPED = "skipped"
VERDICTS = frozenset({PASS, FAIL, REVIEW, SKIPPED})


# --- time ---------------------------------------------------------------------------------


class Clock(Protocol):
    """Wall clock, monotonic clock and the one pause the tools make."""

    def now(self) -> datetime: ...

    def monotonic(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    """The real clocks. ``sleep`` is called only by ``settle``, never inside a loop."""

    def now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds))


def utc_text(moment: datetime) -> str:
    """``YYYY-MM-DDTHH:MM:SSZ`` of an aware datetime, in UTC."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(text: str) -> datetime | None:
    """An aware datetime from an RFC 3339 time (``Z`` or an offset), or None."""
    value = (text or "").strip()
    if not value:
        return None
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def percentile(values: Iterable[float], q: float) -> float | None:
    """The nearest-rank percentile ``q`` (0 < q <= 100) of ``values``, or None if empty.

    Nearest rank: the smallest value with at least ``q`` percent of the values at or below
    it. For 5 values the 95th percentile is the largest one.
    """
    ordered = sorted(values)
    if not ordered:
        return None
    if not 0 < q <= 100:
        raise ValueError("q must be in (0, 100]")
    rank = max(1, math.ceil(q / 100.0 * len(ordered)))
    return ordered[rank - 1]


# --- secrets and redaction ----------------------------------------------------------------


def secret_values(env: Mapping[str, str]) -> tuple[str, ...]:
    """The key values the tools hold, so that ``redact`` can remove them from any text."""
    found = []
    for name in (ENV_API_KEY, ENV_OPERATOR_KEY):
        value = (env.get(name) or "").strip()
        if value:
            found.append(value)
    return tuple(found)


def redact(text: str, secrets: Sequence[str]) -> str:
    """``text`` with every occurrence of a held secret replaced by ``[redacted]``."""
    result = text
    for value in sorted(secrets, key=len, reverse=True):
        if value:
            result = result.replace(value, REDACTED)
    return result


def redact_value(value: Any, secrets: Sequence[str]) -> Any:
    """A JSON-like value with ``redact`` applied to every string in it."""
    if isinstance(value, str):
        return redact(value, secrets)
    if isinstance(value, Mapping):
        return {str(key): redact_value(item, secrets) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [redact_value(item, secrets) for item in value]
    return value


# --- recording ----------------------------------------------------------------------------


class Recorder:
    """Appends one JSON object per line to a result file and echoes a short line.

    Every record passes through ``redact_value`` with the held secrets. The file lives in
    the output directory, outside Git (``.artifacts/`` is ignored).
    """

    def __init__(
        self,
        path: Path | None,
        *,
        clock: Clock,
        secrets: Sequence[str] = (),
        echo: Callable[[str], None] | None = print,
    ) -> None:
        self.path = path
        self.records: list[dict[str, Any]] = []
        self._clock = clock
        self._secrets = tuple(secrets)
        self._echo = echo
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, kind: str, **details: Any) -> dict[str, Any]:
        entry: dict[str, Any] = {"utc": utc_text(self._clock.now()), "kind": kind}
        entry.update(redact_value(details, self._secrets))
        self.records.append(entry)
        if self.path is not None:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, sort_keys=True) + "\n")
        if self._echo is not None:
            summary = entry.get("summary") or entry.get("text") or ""
            self._echo(f"{entry['utc']} {kind} {summary}".rstrip())
        return entry


def read_records(path: Path) -> list[dict[str, Any]]:
    """The JSON lines of a result file, skipping blank lines."""
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            item = json.loads(line)
            if isinstance(item, dict):
                records.append(item)
    return records


# --- external commands --------------------------------------------------------------------


@dataclass(frozen=True)
class CommandResult:
    """The outcome of one external command (or of its DRY_RUN stand-in)."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    seconds: float
    dry_run: bool

    @property
    def ok(self) -> bool:
        return self.returncode == 0


Executor = Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]


def _execute(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout, check=False)


class Runner:
    """Runs one command, or in DRY_RUN mode records it and runs nothing.

    A command never carries a secret: keys are read from the environment by the tool,
    and a secret value that must be entered is an owner step, not a command.
    """

    def __init__(
        self,
        *,
        dry_run: bool,
        recorder: Recorder,
        clock: Clock,
        execute: Executor | None = None,
    ) -> None:
        self.dry_run = dry_run
        self._recorder = recorder
        self._clock = clock
        self._execute: Executor = execute or _execute

    def run(
        self, argv: Sequence[str], *, timeout: float, purpose: str, mutating: bool = False
    ) -> CommandResult:
        command = tuple(str(part) for part in argv)
        if self.dry_run:
            self._recorder.record(
                "command",
                summary=f"DRY_RUN, not run: {shell_text(command)}",
                purpose=purpose,
                argv=list(command),
                mutating=mutating,
                dry_run=True,
            )
            return CommandResult(command, 0, "", "", 0.0, True)
        started = self._clock.monotonic()
        try:
            completed = self._execute(command, timeout)
            returncode, stdout, stderr = completed.returncode, completed.stdout, completed.stderr
        except subprocess.TimeoutExpired:
            returncode, stdout, stderr = 124, "", f"timed out after {timeout:g} s"
        except OSError as error:
            returncode, stdout, stderr = 127, "", f"could not start: {type(error).__name__}"
        seconds = round(self._clock.monotonic() - started, 3)
        self._recorder.record(
            "command",
            summary=f"exit {returncode} in {seconds} s: {shell_text(command)}",
            purpose=purpose,
            argv=list(command),
            mutating=mutating,
            dry_run=False,
            returncode=returncode,
            seconds=seconds,
            stderr_tail=stderr[-400:],
        )
        return CommandResult(command, returncode, stdout or "", stderr or "", seconds, False)


def shell_text(argv: Sequence[str]) -> str:
    """A readable one-line form of a command, quoting parts that need it."""
    quoted = []
    for part in argv:
        if part and re.fullmatch(r"[A-Za-z0-9_./:=@%+,-]+", part):
            quoted.append(part)
        else:
            quoted.append("'" + part.replace("'", "'\\''") + "'")
    return " ".join(quoted)


# --- HTTP ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class HttpResult:
    """One HTTP exchange. ``status`` is 0 when no response arrived."""

    status: int
    body: bytes
    seconds: float
    error: str = ""

    def json(self) -> Any:
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None


class HttpClient:
    """Plain HTTP calls with a timeout; redirects are not followed."""

    def __init__(self, base_url: str, *, clock: Clock) -> None:
        self.base_url = base_url.rstrip("/")
        self._clock = clock
        self._opener = urllib.request.build_opener(_NoRedirect)

    def request(
        self,
        method: str,
        path: str,
        *,
        timeout: float,
        payload: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResult:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(self.base_url + path, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        started = self._clock.monotonic()
        try:
            with self._opener.open(request, timeout=timeout) as response:
                body = response.read()
                status = int(response.status)
            error = ""
        except urllib.error.HTTPError as http_error:
            status, body, error = int(http_error.code), http_error.read(), ""
        except TimeoutError:
            status, body, error = 0, b"", "timeout"
        except urllib.error.URLError as url_error:
            reason = url_error.reason
            status, body = 0, b""
            error = "timeout" if isinstance(reason, TimeoutError) else type(reason).__name__
        except OSError as os_error:
            status, body, error = 0, b"", type(os_error).__name__
        return HttpResult(status, body, round(self._clock.monotonic() - started, 3), error)

    def get(self, path: str, *, timeout: float) -> HttpResult:
        return self.request("GET", path, timeout=timeout)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def bearer(key: str) -> dict[str, str]:
    """The authorization header for a key. Never recorded."""
    return {"Authorization": f"Bearer {key}"}


def chat_payload(prompt: str, *, model: str = DEFAULT_CHAT_MODEL) -> dict[str, Any]:
    """One user turn as an OpenAI-style chat request with no earlier history.

    A request without history is a new conversation for the API server (assumption to
    confirm with ADR 0070: the server keys sessions on the history it receives).
    """
    return {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False}


def reply_text(body: Any) -> str:
    """The assistant text of a chat completion, or an empty string."""
    if not isinstance(body, Mapping):
        return ""
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], Mapping):
        return ""
    message = choices[0].get("message")
    if not isinstance(message, Mapping):
        return ""
    content = message.get("content")
    return content if isinstance(content, str) else ""


def reply_model(body: Any) -> str:
    """The ``model`` field of a chat completion, or an empty string."""
    if isinstance(body, Mapping) and isinstance(body.get("model"), str):
        return str(body["model"])
    return ""


# --- /health ------------------------------------------------------------------------------


def dependency_status(health: Any, name: str) -> str:
    """The status word of one dependency in a ``/health`` body, or ``unknown``."""
    if not isinstance(health, Mapping):
        return UNKNOWN
    dependencies = health.get("dependencies")
    if not isinstance(dependencies, Mapping):
        return UNKNOWN
    entry = dependencies.get(name)
    if isinstance(entry, Mapping) and isinstance(entry.get("status"), str):
        return str(entry["status"]).strip().lower() or UNKNOWN
    return UNKNOWN


def is_healthy(status: str) -> bool:
    return status in HEALTHY_STATUSES


def marked(health: Any, names: Iterable[str]) -> bool:
    """True when every named dependency is reported, and none of them as healthy."""
    statuses = [dependency_status(health, name) for name in names]
    return bool(statuses) and all(s != UNKNOWN and not is_healthy(s) for s in statuses)


def all_healthy(health: Any, names: Iterable[str]) -> bool:
    return all(is_healthy(dependency_status(health, name)) for name in names)


def health_field(health: Any, *path: str) -> Any:
    """A nested field of a ``/health`` body, or None."""
    value: Any = health
    for part in path:
        if not isinstance(value, Mapping):
            return None
        value = value.get(part)
    return value


def chat_available(health: Any) -> bool | None:
    value = health_field(health, "chat", "available")
    return value if isinstance(value, bool) else None


# --- settings -----------------------------------------------------------------------------


@dataclass
class Settings:
    """Where the tools act. Keys come from the environment and are never printed."""

    instance: str = INSTANCE
    region: str = REGION
    project: str = ""
    base_url: str = ""
    bucket: str = ""
    chat_model: str = DEFAULT_CHAT_MODEL
    log_filter: str = ""
    out_dir: Path = DEFAULT_OUT_DIR
    api_key: str = field(default="", repr=False)
    operator_key: str = field(default="", repr=False)

    @property
    def runtime_member(self) -> str:
        project = self.project or "<project>"
        return f"serviceAccount:{RUNTIME_IDENTITY}@{project}.iam.gserviceaccount.com"

    def public(self) -> dict[str, Any]:
        """The settings without the keys: only whether each key is present."""
        return {
            "instance": self.instance,
            "region": self.region,
            "project": self.project or "<gcloud default project>",
            "base_url": self.base_url or "<from the instance description>",
            "bucket": self.bucket or "<state bucket, set M8_BUCKET>",
            "chat_model": self.chat_model,
            "log_filter": self.log_filter,
            "api_key_present": bool(self.api_key),
            "operator_key_present": bool(self.operator_key),
        }


def settings_from_env(env: Mapping[str, str], **overrides: Any) -> Settings:
    settings = Settings(
        project=(env.get(ENV_PROJECT) or "").strip(),
        base_url=(env.get(ENV_BASE_URL) or "").strip().rstrip("/"),
        bucket=(env.get(ENV_BUCKET) or "").strip(),
        chat_model=(env.get(ENV_CHAT_MODEL) or "").strip() or DEFAULT_CHAT_MODEL,
        log_filter=(env.get(ENV_LOG_FILTER) or "").strip(),
        api_key=(env.get(ENV_API_KEY) or "").strip(),
        operator_key=(env.get(ENV_OPERATOR_KEY) or "").strip(),
    )
    changes = {
        name: value for name, value in overrides.items() if value is not None and value != ""
    }
    return dataclasses.replace(settings, **changes)


def dry_run_forced(env: Mapping[str, str]) -> bool:
    """True when the environment demands DRY_RUN (``DRY_RUN`` set to anything but 0)."""
    value = (env.get(ENV_DRY_RUN) or "").strip().lower()
    return value not in ("", "0", "false", "no")


# The 48-hour window of M9 started at this time (relayed by the coordinating session;
# planning/prompts/2026-11-15T101116Z-coordinator-relays-window-start-and-drill-freeze.md).
WINDOW_START_UTC = "2026-11-15T09:20:57Z"
OUTSIDE_WINDOW_FLAG = "--outside-window"


def window_refusal(*, live: bool, outside_window: bool) -> str:
    """Why a live step that stops or starts the instance, or changes a secret, an IAM
    binding, a snapshot object or a dependency of the running agent, is refused.

    Such a step voids the 48-hour window that runs since ``WINDOW_START_UTC`` (AGENTS.md;
    TEST_PLAN Section 13). The operator passes ``--outside-window`` only after the window
    has ended, or after the owner chose to void it (ADR 0081 Q20). Chat turns, run-now and
    read-only reads are normal use and need no such flag.
    """
    if not live or outside_window:
        return ""
    return (
        f"refused: the 48-hour window runs since {WINDOW_START_UTC}; this step would void "
        f"it. Pass {OUTSIDE_WINDOW_FLAG} only after the window has ended or the owner chose "
        "to void it (ADR 0081 Q20)"
    )


def live_refusal(*, live: bool, confirm: str, target: str, env: Mapping[str, str]) -> str:
    """Why a live run is refused, or an empty string when it may go ahead."""
    if not live:
        return ""
    if dry_run_forced(env):
        return "DRY_RUN is set in the environment; unset it for a live run"
    if confirm != target:
        return f"--confirm must equal {target!r} for a live run"
    return ""


# --- gcloud commands (value-free formats) -------------------------------------------------


def _project(settings: Settings) -> list[str]:
    return ["--project", settings.project] if settings.project else []


def instance_describe(settings: Settings) -> list[str]:
    return [
        "gcloud",
        "beta",
        "run",
        "instances",
        "describe",
        settings.instance,
        "--region",
        settings.region,
        *_project(settings),
        "--quiet",
        "--format=json(metadata.name,metadata.generation,status)",
    ]


def instance_url(settings: Settings) -> list[str]:
    return [
        "gcloud",
        "beta",
        "run",
        "instances",
        "describe",
        settings.instance,
        "--region",
        settings.region,
        *_project(settings),
        "--quiet",
        "--format=value(status.urls[0])",
    ]


def instance_stop(settings: Settings) -> list[str]:
    return [
        "gcloud",
        "beta",
        "run",
        "instances",
        "stop",
        settings.instance,
        "--region",
        settings.region,
        *_project(settings),
        "--quiet",
    ]


def instance_start(settings: Settings) -> list[str]:
    return [
        "gcloud",
        "beta",
        "run",
        "instances",
        "start",
        settings.instance,
        "--region",
        settings.region,
        *_project(settings),
        "--quiet",
    ]


def logging_read(
    settings: Settings, log_filter: str, *, freshness: str = "30m", limit: int = 200
) -> list[str]:
    combined = f"({settings.log_filter}) AND ({log_filter})" if settings.log_filter else log_filter
    return [
        "gcloud",
        "logging",
        "read",
        combined,
        *_project(settings),
        f"--freshness={freshness}",
        "--order=asc",
        f"--limit={limit}",
        "--format=json(timestamp,jsonPayload)",
        "--quiet",
    ]


def kind_filter(kind: str, *, since: datetime | None = None, extra: str = "") -> str:
    parts = [f'jsonPayload.kind="{kind}"']
    if since is not None:
        parts.append(f'timestamp>="{utc_text(since)}"')
    if extra:
        parts.append(extra)
    return " AND ".join(parts)


def secret_list(settings: Settings) -> list[str]:
    return [
        "gcloud",
        "secrets",
        "list",
        f"--filter=name:{SECRET_PREFIX}",
        *_project(settings),
        "--format=value(name)",
        "--quiet",
    ]


def secret_newest_enabled_version(settings: Settings, secret: str) -> list[str]:
    return [
        "gcloud",
        "secrets",
        "versions",
        "list",
        secret,
        *_project(settings),
        "--filter=state:ENABLED",
        "--sort-by=~createTime",
        "--limit=1",
        "--format=value(name)",
        "--quiet",
    ]


def secret_version_disable(settings: Settings, secret: str, version: str) -> list[str]:
    return [
        "gcloud",
        "secrets",
        "versions",
        "disable",
        version,
        f"--secret={secret}",
        *_project(settings),
        "--quiet",
    ]


def secret_version_enable(settings: Settings, secret: str, version: str) -> list[str]:
    return [
        "gcloud",
        "secrets",
        "versions",
        "enable",
        version,
        f"--secret={secret}",
        *_project(settings),
        "--quiet",
    ]


def bucket_binding(settings: Settings, role: str, *, remove: bool) -> list[str]:
    verb = "remove-iam-policy-binding" if remove else "add-iam-policy-binding"
    return [
        "gcloud",
        "storage",
        "buckets",
        verb,
        f"gs://{settings.bucket or '<bucket>'}",
        f"--member={settings.runtime_member}",
        f"--role={role}",
        *_project(settings),
        "--quiet",
    ]


def storage_copy(settings: Settings, local: str, object_name: str) -> list[str]:
    return [
        "gcloud",
        "storage",
        "cp",
        local,
        f"gs://{settings.bucket or '<bucket>'}/{object_name}",
        "--if-generation-match=0",
        *_project(settings),
        "--quiet",
    ]


def storage_remove(settings: Settings, object_name: str) -> list[str]:
    return [
        "gcloud",
        "storage",
        "rm",
        f"gs://{settings.bucket or '<bucket>'}/{object_name}",
        *_project(settings),
        "--quiet",
    ]


def parse_log_entries(stdout: str) -> list[dict[str, Any]]:
    """The entries of ``gcloud logging read --format=json``, each with ``timestamp`` and
    ``jsonPayload``; anything that is not such a list gives an empty list."""
    try:
        data = json.loads(stdout or "[]")
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def payload(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    value = entry.get("jsonPayload")
    return value if isinstance(value, Mapping) else {}


def last_path_segment(name: str) -> str:
    """``7`` from ``projects/1/secrets/x/versions/7``; the input when it has no slash."""
    return name.strip().rsplit("/", 1)[-1]


# --- waiting ------------------------------------------------------------------------------


def settle(clock: Clock, recorder: Recorder, seconds: float, *, reason: str, dry_run: bool) -> None:
    """One straight-line pause before one observation. Never call this from a loop."""
    if dry_run:
        recorder.record("wait", summary=f"DRY_RUN, would wait {seconds:g} s: {reason}")
        return
    recorder.record("wait", summary=f"waiting {seconds:g} s: {reason}", seconds=seconds)
    clock.sleep(seconds)


InputFn = Callable[[str], str]


def wait_for_operator(
    prompt: str,
    *,
    clock: Clock,
    recorder: Recorder,
    input_fn: InputFn | None,
    not_before: datetime | None = None,
) -> bool:
    """Block on the operator's Enter, and re-ask while it comes before ``not_before``.

    Returns False when no operator is attached (``input_fn`` is None); the step is then
    recorded as skipped. The loop blocks on input only: it never sleeps.
    """
    if input_fn is None:
        recorder.record("operator", summary=f"skipped, no operator attached: {prompt}")
        return False
    target = f" (not before {utc_text(not_before)})" if not_before is not None else ""
    recorder.record("operator", summary=f"waiting for the operator: {prompt}{target}")
    answer = input_fn(f"{prompt}{target} - press Enter to continue: ")
    while not_before is not None and clock.now() < not_before:
        recorder.record("operator", summary=f"too early; wait until {utc_text(not_before)}")
        answer = input_fn(f"Too early. Press Enter at or after {utc_text(not_before)}: ")
    recorder.record("operator", summary="operator continued", answer=answer[:200])
    return True


def ask_operator(question: str, *, recorder: Recorder, input_fn: InputFn | None) -> str:
    """A pass/fail/review answer from the operator for a manual observation."""
    if input_fn is None:
        recorder.record("observation", summary=f"needs review (no operator): {question}")
        return REVIEW
    answer = input_fn(f"{question} [y = pass, n = fail, other = needs review]: ").strip().lower()
    if answer in ("y", "yes"):
        verdict = PASS
    elif answer in ("n", "no"):
        verdict = FAIL
    else:
        verdict = REVIEW
    recorder.record("observation", summary=f"{verdict}: {question}", verdict=verdict)
    return verdict


def combine(verdicts: Iterable[str]) -> str:
    """One verdict from many: fail beats needs_review beats skipped beats pass."""
    seen = set(verdicts)
    for verdict in (FAIL, REVIEW, SKIPPED):
        if verdict in seen:
            return verdict
    return PASS


def environment() -> dict[str, str]:
    return dict(os.environ)
