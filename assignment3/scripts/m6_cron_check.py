#!/usr/bin/env python3
"""Offline check of the M6 proactive jobs on the pinned Hermes (ADR 0060 point 11).

The three proactive cron jobs (``a3-briefing``, ``a3-recap``, ``a3-watcher``) run on the
real scheduler of Hermes v0.22.7, in a throwaway Hermes home, so that these claims are
shown on Hermes itself and not only with test doubles of Hermes:

- the veto path of ADR 0060 point 1: the plugin's ``pre_llm_call`` hook renders every
  proactive run in code, and no run makes a model request (a dummy model on loopback
  counts every request it receives);
- the run-now path (T-PRO-07, T-PRO-12): the operator endpoint asks the Hermes API server
  to run the briefing and the recap now, and those runs go through the same plugin job
  function as the scheduled runs;
- the scheduler rule of planning/IMPLEMENTATION_PLAN.md section 3.6 that M6 owes (ADR 0061
  point 5): three consecutive watcher polls with a change each fire in consecutive slots
  and deliver, and the poll after them, without a change, is silent;
- registration against the real Hermes store is idempotent (carried M5 row 17).

What it does, on this laptop only:

1. builds a fresh Hermes home in a new run directory outside the repository: the security
   baseline of ``a3_assistant/hermes_config.py`` plus a model provider that points at the
   dummy model, a copy of the plugin, and the synthetic profile (``python -m a3_state
   seed``);
2. starts the real broker with the labeled fake Google of the test harness, serving a
   synthetic calendar and mailbox (invented names, example domains) that this check changes
   between watcher polls;
3. registers the jobs twice with ``python -m a3_state register --print-run-now-env``, the
   briefing 2 to 3 minutes ahead, then switches, for this run only, the three jobs to the
   local delivery of Hermes and the watcher to every minute (the cron store adapter of the
   registration, under the Hermes interpreter);
4. starts the gateway with its API server on a free loopback port and a key made for this
   run (never printed, never written to a file), and the run-now operator endpoint with a
   key of its own; posts run-now for the briefing at once (before the scheduler's first
   tick, the best case of the wait for a tick);
5. waits, with bounds, for the run-now runs, the scheduled briefing and four watcher polls,
   changing the synthetic data before each of the first three polls, and posts run-now for
   the recap right after the third poll was claimed (about the worst case of the wait for
   a tick; the recap then reads the ledger records of the runs before it);
6. reads, read-only, the Hermes execution and delivery databases, the local delivery
   output, the plugin log lines, the plugin ledgers and the dummy model's count;
7. writes one JSON result file with the verdicts and stops every process it started.

What it never does: read or write the owner's Hermes homes, call Google, Telegram, a model
provider or any other address that is not loopback, change the repository (``--workdir``
and ``--out`` inside it, the main checkout of a worktree included, are refused), or make a
chat turn. Hermes, the broker and the operator run under ``sandbox-exec`` with a profile
that refuses every outbound IP connection that is not loopback and every access to the
protected directories; the default ``--sandbox on`` stops the check before anything starts
when that cannot be applied.

Exit status: 0 finished and every gating verdict passed; 2 usage; 3 stopped before
anything was started; 4 finished and a gating verdict is false; 5 finished, no gating
verdict is false and at least one could not be shown; 130, 143 or 129 interrupted; 1
failed midway.

Standard library only. Runs under the system ``python3`` (3.13 or newer). See
``deploy/m6-cron-check-run.md``.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import importlib
import json
import os
import re
import secrets
import shutil
import signal
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from datetime import time as clock_time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]


def _load_gate() -> Any:
    """``scripts/m4_live_gate.py`` as a module: its helpers are reused here, not copied.

    Loaded by its fixed name from this directory (appended to the import path, so that no
    module of the caller is shadowed), without writing bytecode into the repository.
    """
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.append(here)
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        return importlib.import_module("m4_live_gate")
    finally:
        sys.dont_write_bytecode = saved


# Reused from scripts/m4_live_gate.py, imported as a module above: PreflightError,
# ProcessGroup, finish_processes, child_environment, broker_environment, sandbox_profile,
# sandbox_prefix_for, sandbox_fell_back, SANDBOX_FALLBACK_NOTE, SANDBOX_EXEC,
# protected_paths, repository_tops, check_output_paths, forbidden_place, real_path,
# check_hermes, load_hermes_config, build_config, contains_baseline, install_plugin,
# isolation_findings, hermes_version_line, run_command, start_background, http_call,
# free_port, port_open, utc_text, parse_utc, git_facts, broker_report, denied_connections,
# remove_control_socket_dirs, write_result_with_fallback, stop_code,
# raise_on_stop_signals, ignore_stop_signals and restore_signals.
gate: Any = _load_gate()
PreflightError: Any = gate.PreflightError

SCHEMA = "a3-m6-cron-check/1"
CHECK = (
    "M6 proactive jobs on the pinned Hermes: veto path (ADR 0060 point 1), run-now path "
    "(T-PRO-07, T-PRO-12), 0 model calls (T-PRO-06), 3 consecutive change polls "
    "(IMPLEMENTATION_PLAN section 3.6, ADR 0061 point 5), registration against the real "
    "Hermes store (carried M5 row 17)"
)
RUNNER = "scripts/m6_cron_check.py"
PLUGIN_NAME = "a3_assistant"
PINNED_VERSION = "v0.22.7"
DEFAULT_HERMES_ROOT = ROOT / ".artifacts" / "hermes-v0.22.7"
# The owner's Hermes homes beside the pinned clone; protected in addition to ~/.hermes.
OWNER_HOME_NAMES: tuple[str, ...] = ("hermes-home", "hermes-home-owner")
RESULT_NAME = "m6-cron-check-result.json"
RUN_DIR_PREFIX = "a3-m6-cron"
BROKER_CHILD_FLAG = "--fake-broker-child"
JOBS_CHILD_FLAG = "--jobs-child"
DEADLINE_SCRIPT = (
    ROOT
    / "skills"
    / "deadline-radar"
    / "skills"
    / "deadline-radar"
    / "scripts"
    / "deadline_radar.py"
)

# The jobs as src/a3_state/registration.py names and schedules them (a test compares).
BRIEFING_JOB = "a3-briefing"
RECAP_JOB = "a3-recap"
WATCHER_JOB = "a3-watcher"
PROACTIVE_JOBS: tuple[str, ...] = (BRIEFING_JOB, RECAP_JOB, WATCHER_JOB)
RUN_NOW_JOBS: tuple[str, ...] = (BRIEFING_JOB, RECAP_JOB)
RUN_NOW_VARIABLE = "A3_RUN_NOW_JOBS"
DEPLOYED_WATCHER_SCHEDULE = "*/5 * * * *"
RUN_WATCHER_SCHEDULE = "* * * * *"
LOCAL_TARGET = "local"
_JOB_ID = re.compile(r"[0-9a-f]{12}")

# What the plugin writes (ADR 0060, SPEC section 5.1): one JSON line per proactive run.
PLUGIN_COMPONENT = "a3-proactive"
OPERATOR_COMPONENT = "a3-operator"
TRIGGER_SCHEDULE = "schedule"
TRIGGER_RUN_NOW = "run_now"
SOURCE_CRON = "cron"
OPERATOR_PATH_RUN_NOW = "api_jobs_run"
# The field of the job_run log line that names the job function; the first one present
# counts.
FUNCTION_KEYS: tuple[str, ...] = ("function", "jobFunction", "job_function", "handler")
PLUGIN_LINE_KEYS: tuple[str, ...] = (
    "ts",
    "kind",
    "job",
    "source",
    "trigger",
    "operatorPath",
    "executionId",
    "outcome",
    "items",
    "markerDecision",
    "catchUp",
    "error",
    "latencyMs",
    *FUNCTION_KEYS,
)
ACTIVITY_KEYS: tuple[str, ...] = (
    "ts",
    "job",
    "trigger",
    "execution_id",
    "source",
    "operator_path",
    "outcome",
    "items",
)
DELIVERY_KINDS: tuple[str, ...] = ("briefing", "recap", "alert")
ITEM_KINDS: tuple[str, ...] = ("alert", "new_event")

# Hermes treats these as silence in a cron reply (gateway/response_filters.py:19-22 and
# :148-166 of the pinned source); only the ASCII markers are written here.
SILENT_PREFIX = "[SILENT]"
SILENT_MARKERS: frozenset[str] = frozenset({"[SILENT]", "SILENT", "NO_REPLY", "NO REPLY"})
FINISHED_STATES: frozenset[str] = frozenset({"completed", "failed", "unknown", "cancelled"})
IN_FLIGHT_STATES: frozenset[str] = frozenset({"claimed", "running"})
MISSED_STATE = "missed"

DEFAULT_TIMEZONE = "America/Los_Angeles"
LEAD_MINUTES = 30
# The lead-window event enters its window this many seconds after the first poll started:
# after the second poll (about 60 s) and before the third (about 120 s).
LEAD_ENTRY_SECONDS = 100
CHANGE_POLLS = 3
WATCHER_POLLS = CHANGE_POLLS + 1
# When each run-now request is made. A request waits for the next scheduler tick, and the
# ticks are 60 s apart, so the moment decides the wait. The briefing's request is made as
# soon as the operator listens, which is before the scheduler's first tick: it runs in that
# tick (the best case). The recap's request is made right after the watcher poll named here
# was claimed, so it waits almost a whole interval (about the worst case), and its recap
# reads the ledger records of the runs before it. It is made between two waits, never from
# inside the waiting loop, so that no waiting loop of this file starts a run.
EARLY_RUN_NOW_JOBS: tuple[str, ...] = (BRIEFING_JOB,)
LATE_RUN_NOW_JOB = RECAP_JOB
LATE_RUN_NOW_AFTER_POLL = CHANGE_POLLS
SLOT_SECONDS = 60.0
RUN_NOW_LIMIT_SECONDS = 120.0  # T-PRO-07
BRIEFING_AHEAD_SECONDS = 120

DUMMY_MODEL = "dummy-model"
DUMMY_REPLY = "Dummy model reply of the M6 cron check: a model request was made."
CONTEXT_LENGTH = 65536
REASONING_EFFORT = "low"

DEFAULT_START_TIMEOUT = 120.0
DEFAULT_MAX_MINUTES = 15.0
MIN_MAX_MINUTES = 8.0
# Seconds kept for stopping the processes and writing the result.
CLEANUP_RESERVE_SECONDS = 60.0
WAIT_STEP_SECONDS = 0.5
FIRST_POLL_LIMIT_SECONDS = 180.0
NEXT_POLL_LIMIT_SECONDS = 150.0
RUN_NOW_WAIT_SECONDS = 150.0
BRIEFING_WAIT_SECONDS = 180.0
SETTLE_SECONDS = 30.0
MAX_TEXT_CHARS = 4000
RUN_WINDOW_BEFORE = 0.5
RUN_WINDOW_AFTER = 1.0

DATA_FILE = "google-data.json"
STATS_FILE = "fake-google-stats.json"
PORT_FILE = "port.txt"
OWNER_ADDRESS = "juniper.vale@example.com"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_PREFLIGHT = 3
EXIT_VERDICT_FALSE = 4
EXIT_NOT_SHOWN = 5

_LOG_TIME = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3}) ")
_SKIP_LINE = re.compile(
    r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3}) \w+ cron\.scheduler: "
    r"Job '([0-9a-f]{12})': agent returned \[SILENT\]"
)
# The gateway's line when its cron ticker starts; the first tick follows at once
# (cron/scheduler_provider.py 450, 559 and 597 of the pinned source).
_SCHEDULER_START_LINE = re.compile(
    r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3}) \w+ cron\.scheduler_provider: "
    r"(?:In-process|Multiplex) cron scheduler started"
)
_PROMPT_FRAME = re.compile(r"(?m)^\*\*Prompt Characters:\*\* (\d+)\n## Prompt\n\n")
_RESPONSE_FRAME = re.compile(r"\*\*Response Characters:\*\* (\d+)\n## Response\n\n")
_LEDGER_FILE = re.compile(r"(activity|deliveries)-\d{4}-\d{2}-\d{2}\.jsonl\Z")
_OR_GROUP = re.compile(r"\(\s*is:unread\s+or\s+is:starred\s*\)")
_DAYS: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS: tuple[str, ...] = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


# --------------------------------------------------------------------- small helpers


def wait_until(
    ready: Callable[[], bool],
    deadline: float,
    step: float = WAIT_STEP_SECONDS,
    *,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], None] = time.sleep,
) -> bool:
    """Call ``ready`` until it returns True or the monotonic ``deadline`` has passed.

    The only waiting loop of this file: every bounded wait of the check goes through it.
    Returns whether ``ready`` returned True.
    """
    while True:
        if ready():
            return True
        left = deadline - clock()
        if left <= 0:
            return False
        pause(min(step, left))


def epoch(value: object) -> float | None:
    """Seconds since the epoch of an ISO time text (an offset, ``Z`` or none for UTC)."""
    seconds: float | None = gate.parse_utc(value)
    return seconds


def utc(seconds: float | None) -> str | None:
    """UTC text with milliseconds; None stays None."""
    if seconds is None:
        return None
    text: str = gate.utc_text(seconds)
    return text


def _rounded(value: float | None, digits: int = 3) -> float | None:
    return None if value is None else round(value, digits)


def json_object(text: str) -> dict[str, Any] | None:
    """The JSON object that starts at the first brace of ``text``; None without one."""
    start = text.find("{")
    if start < 0:
        return None
    try:
        value = json.loads(text[start:])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _text(value: object, limit: int = 300) -> str:
    return value[:limit] if isinstance(value, str) else ""


def sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


# ------------------------------------------------------------------------- options


@dataclass(frozen=True)
class Options:
    workdir: Path | None
    out: Path | None
    hermes_root: Path
    timezone: str | None
    sandbox: str
    protect: tuple[Path, ...]
    start_timeout: float
    max_minutes: float


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="m6_cron_check.py",
        description="Run the M6 proactive jobs on the pinned Hermes in a throwaway home, with "
        "a dummy model and a fake broker on loopback, and check the veto path, the run-now "
        "path and the watcher polls.",
    )
    parser.add_argument(
        "--workdir",
        type=Path,
        default=None,
        help="Directory to create the run directory in (default: the system temp "
        "directory). Must be outside the repository and the protected directories.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help=f"Result file (default: {RESULT_NAME} inside the run directory).",
    )
    parser.add_argument(
        "--hermes-root",
        type=Path,
        default=DEFAULT_HERMES_ROOT,
        help="Clone of the pinned Hermes with its .venv (default: .artifacts/hermes-v0.22.7 "
        "in the assignment directory).",
    )
    parser.add_argument(
        "--timezone",
        default=None,
        help="IANA zone of the jobs and the plugin (A3_TIMEZONE). Default: the timezone key "
        f"of the security baseline, else {DEFAULT_TIMEZONE}.",
    )
    parser.add_argument(
        "--sandbox",
        choices=("on", "auto", "off"),
        default="on",
        help="Run Hermes, the broker and the operator under sandbox-exec (loopback only, "
        "protected directories denied). on: stop before anything starts when it cannot be "
        "applied (default). auto: go on without it and say so. off: no sandbox.",
    )
    parser.add_argument(
        "--protect",
        type=Path,
        action="append",
        default=[],
        help="A directory Hermes must not touch, in addition to ~/.hermes, the inherited "
        "HERMES_HOME and the owner homes beside the Hermes clone. Repeatable.",
    )
    parser.add_argument(
        "--start-timeout",
        type=float,
        default=DEFAULT_START_TIMEOUT,
        help="Seconds to wait for the API server to answer /health (default 120).",
    )
    parser.add_argument(
        "--max-minutes",
        type=float,
        default=DEFAULT_MAX_MINUTES,
        help=f"Bound of the whole run in minutes, cleanup included (default "
        f"{DEFAULT_MAX_MINUTES:g}, at least {MIN_MAX_MINUTES:g}).",
    )
    return parser


def _zone_known(name: str) -> bool:
    try:
        ZoneInfo(name)
    except Exception:  # an unknown or malformed key
        return False
    return True


def parse_args(argv: Sequence[str] | None = None) -> Options:
    """Parse the command line. Exits with status 2 on a usage error (argparse)."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.start_timeout <= 0:
        parser.error("--start-timeout must be positive")
    if not MIN_MAX_MINUTES <= args.max_minutes <= 120:
        parser.error(f"--max-minutes is a number from {MIN_MAX_MINUTES:g} to 120")
    zone = args.timezone.strip() if isinstance(args.timezone, str) else None
    if zone is not None and not _zone_known(zone):
        parser.error("--timezone is not a known IANA time zone")
    return Options(
        workdir=args.workdir,
        out=args.out,
        hermes_root=args.hermes_root,
        timezone=zone or None,
        sandbox=args.sandbox,
        protect=tuple(args.protect),
        start_timeout=float(args.start_timeout),
        max_minutes=float(args.max_minutes),
    )


def resolve_timezone(chosen: str | None, baseline: Mapping[str, Any]) -> str:
    """The zone of the run: the option, else the baseline's timezone key, else the default."""
    if chosen:
        return chosen
    value = baseline.get("timezone")
    if isinstance(value, str) and value.strip() and _zone_known(value.strip()):
        return value.strip()
    return DEFAULT_TIMEZONE


# -------------------------------------------------------------------------- places


def protected_places(options: Options, environ: Mapping[str, str]) -> list[Path]:
    """What Hermes must not touch: what the gate runner protects, and the owner homes.

    The gate runner protects ``~/.hermes``, the inherited ``HERMES_HOME`` and each
    ``--protect`` directory; the two owner homes beside the Hermes clone are added. Only
    names are resolved; nothing inside them is opened.
    """
    found: list[Path] = list(gate.protected_paths(options, environ))
    parent = Path(os.path.abspath(options.hermes_root)).parent
    for name in OWNER_HOME_NAMES:
        candidate = parent / name
        for form in (Path(os.path.abspath(candidate)), Path(os.path.realpath(candidate))):
            if form not in found:
                found.append(form)
    return found


def choose_run_dir(
    options: Options, protected: Sequence[Path], repo_tops: Sequence[Path], *, stamp: str = ""
) -> Path:
    """Create the run directory: always new, never in the repository or a protected place.

    Copied from ``choose_run_dir`` of scripts/m4_live_gate.py, which names its directories
    after the gate run; the refusal itself is the gate's ``forbidden_place``.
    """
    stamp = stamp or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    chosen = options.workdir if options.workdir is not None else Path(tempfile.gettempdir())
    base: Path = gate.real_path(chosen)
    if gate.forbidden_place(base, [*repo_tops, ROOT, *protected]) is not None:
        raise PreflightError(
            "The work directory is inside the repository or a protected Hermes "
            "directory; pass --workdir with a directory outside them."
        )
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{RUN_DIR_PREFIX}-{stamp}-", dir=str(base)))


# ------------------------------------------------------------- configuration, env


def build_run_config(baseline: Mapping[str, Any], model_base_url: str) -> dict[str, Any]:
    """The security baseline plus the keys of the dummy model, built by the gate runner.

    ``model`` (an OpenAI-compatible provider on loopback), ``agent.reasoning_effort`` and
    ``auxiliary.title_generation.enabled: false``; no baseline value is changed.
    """
    config: dict[str, Any] = gate.build_config(
        baseline,
        model=DUMMY_MODEL,
        base_url=model_base_url,
        context_length=CONTEXT_LENGTH,
        reasoning_effort=REASONING_EFFORT,
    )
    return config


def configuration_facts(config: Mapping[str, Any], baseline: Mapping[str, Any]) -> dict[str, Any]:
    """What the result says about the configuration of the run."""
    cron = baseline.get("cron")
    wrap = cron.get("wrap_response") if isinstance(cron, Mapping) else None
    model = config.get("model")
    return {
        "source": "a3_assistant/hermes_config.py security_baseline() plus the model keys "
        "(scripts/m4_live_gate.py build_config)",
        "config_contains_baseline": bool(gate.contains_baseline(config, baseline)),
        "added_top_level_keys": sorted(set(config) - set(baseline)),
        "model_provider": model.get("provider") if isinstance(model, Mapping) else None,
        "model_base_url_is_loopback": isinstance(model, Mapping)
        and str(model.get("base_url", "")).startswith("http://127.0.0.1:"),
        "baseline_timezone_key": baseline.get("timezone"),
        "baseline_cron_wrap_response": wrap,
        "note": "With the local delivery of this run Hermes keeps the reply before any "
        "wrapping (cron/scheduler.py run_job writes the final response into the output "
        "document), so the comparison with the ledger text does not depend on "
        "cron.wrap_response; the deployed Telegram delivery does.",
    }


def hermes_environment(
    home: Path, environ: Mapping[str, str], *, zone: str, state_dir: Path
) -> dict[str, str]:
    """The environment of Hermes and its commands, built from nothing by the gate runner.

    Added: the zone (``TZ`` and ``A3_TIMEZONE``), the news section on (so that its line is
    rendered), the lead time of the watcher, a run-time directory of the state sync inside
    the run directory, the deadline-radar script of the repository and ``src`` on the
    import path (the registration and the plugin's optional import of ``a3_state``).
    """
    env: dict[str, str] = dict(gate.child_environment(home, environ))
    env.update(
        {
            "TZ": zone,
            "A3_TIMEZONE": zone,
            "A3_BRIEFING_NEWS": "on",
            "A3_WATCHER_LEAD_MINUTES": str(LEAD_MINUTES),
            "A3_STATE_RUNTIME_DIR": str(state_dir),
            "DEADLINE_RADAR_SCRIPT": str(DEADLINE_SCRIPT),
            "PYTHONPATH": str(ROOT / "src"),
        }
    )
    return env


_OPERATOR_BASE_NAMES: tuple[str, ...] = (
    "PATH",
    "LANG",
    "NO_COLOR",
    "TERM",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONIOENCODING",
    "HOME",
    "USER",
    "LOGNAME",
    "TMPDIR",
    "TZ",
)


def operator_environment(
    base: Mapping[str, str],
    *,
    port: int,
    api_port: int,
    api_key: str,
    operator_key: str,
    run_now_value: str,
) -> dict[str, str]:
    """The environment of the run-now operator: the plain names of ``base`` and its own."""
    env = {name: base[name] for name in _OPERATOR_BASE_NAMES if name in base}
    env.update(
        {
            "PYTHONPATH": str(ROOT / "src"),
            "A3_OPERATOR_HOST": "127.0.0.1",
            "A3_OPERATOR_PORT": str(port),
            "A3_HERMES_API_BASE_URL": f"http://127.0.0.1:{api_port}",
            RUN_NOW_VARIABLE: run_now_value,
            "A3_OPERATOR_KEY": operator_key,
            "API_SERVER_KEY": api_key,
        }
    )
    return env


def briefing_time_for(now: datetime) -> datetime:
    """The scheduled briefing slot: the first whole minute at least 120 s after ``now``.

    So the slot lies 120 to 180 s ahead (``now`` is aware, in the zone of the jobs).
    """
    target = now + timedelta(seconds=BRIEFING_AHEAD_SECONDS)
    slot = target.replace(second=0, microsecond=0)
    if slot < target:
        slot += timedelta(minutes=1)
    return slot


def cron_of(slot: datetime) -> str:
    """The cron expression the registration writes for a daily slot (minute, hour)."""
    return f"{slot.minute} {slot.hour} * * *"


# ---------------------------------------------------------------- synthetic data


@dataclass(frozen=True)
class SyntheticItem:
    """One synthetic calendar event or message of the fake Google (invented, example.*).

    ``poll`` is the watcher poll that must report the item (None when no poll does), and
    ``expect`` the kind of record that poll writes for it: ``new_event`` or an alert kind.
    """

    item_id: str
    kind: str
    title: str
    start: datetime | None = None
    end: datetime | None = None
    received: datetime | None = None
    sender: str = ""
    snippet: str = ""
    description: str = ""
    location: str = ""
    poll: int | None = None
    expect: str = ""

    def summary(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "kind": self.kind,
            "title": self.title,
            "start_utc": utc(self.start.timestamp()) if self.start else None,
            "received_utc": utc(self.received.timestamp()) if self.received else None,
            "reported_by_poll": self.poll,
            "expected_record": self.expect or None,
        }


def today_event_window(now: datetime) -> tuple[datetime, datetime]:
    """An event of today: three hours ahead when that is still today, else three hours ago."""
    later = now + timedelta(hours=3)
    start = later if later.date() == now.date() else now - timedelta(hours=3)
    start = start.replace(second=0, microsecond=0)
    return start, start + timedelta(minutes=45)


def base_items(now: datetime) -> list[SyntheticItem]:
    """The calendar and mailbox the broker serves from the start.

    An event of today, an event tomorrow (the new item of the first poll), an urgent unread
    message and a plain unread one. ``now`` is aware, in the zone of the jobs.
    """
    start, end = today_event_window(now)
    tomorrow = datetime.combine(now.date() + timedelta(days=1), clock_time(10, 0), now.tzinfo)
    future_today = start > now
    return [
        SyntheticItem(
            "m6-today-1",
            "event",
            "Project Lanternfish sync with Tavi Brandt",
            start=start,
            end=end,
            location="Coastal Sensing Lab",
            description="Weekly sync of the lanternfish sensor deployment.",
            poll=1 if future_today else None,
            expect="new_event" if future_today else "",
        ),
        SyntheticItem(
            "m6-new-1",
            "event",
            "Seminar planning with Dr. Osric Pell",
            start=tomorrow,
            end=tomorrow + timedelta(hours=1),
            location="Quillmere Institute room 12",
            description="Plan the spring seminar on coastal sensing.",
            poll=1,
            expect="new_event",
        ),
        SyntheticItem(
            "m6-urgent-1",
            "mail",
            "Action required: freezer log check",
            received=now - timedelta(minutes=20),
            sender="Wren Okafor <wren.okafor@example.org>",
            snippet="Please confirm the freezer log readings before the sample review.",
            poll=1,
            expect="urgent_mail",
        ),
        SyntheticItem(
            "m6-plain-1",
            "mail",
            "Notes from the tide gauge visit",
            received=now - timedelta(minutes=50),
            sender="Tavi Brandt <tavi.brandt@example.com>",
            snippet="Photos and the gauge readings are in the shared folder.",
        ),
    ]


def lead_event(first_poll_started: datetime) -> SyntheticItem:
    """The event that enters the watcher lead window during the run.

    Added before the second poll. Its window opens ``LEAD_ENTRY_SECONDS`` after the first
    poll started: the second poll (about 60 s after the first) sees a new event that is
    still outside the window, the third (about 120 s) sees it inside the window.
    """
    start = (
        first_poll_started + timedelta(minutes=LEAD_MINUTES, seconds=LEAD_ENTRY_SECONDS)
    ).replace(microsecond=0)
    return SyntheticItem(
        "m6-lead-1",
        "event",
        "Freezer log review with Wren Okafor",
        start=start,
        end=start + timedelta(minutes=30),
        location="Field station lab",
        description="Go through the freezer log and the sample list.",
        poll=2,
        expect="new_event",
    )


def second_urgent_mail(now: datetime) -> SyntheticItem:
    """The new urgent message added before the third poll."""
    return SyntheticItem(
        "m6-urgent-2",
        "mail",
        "Urgent: north dock gate closed",
        received=now.replace(microsecond=0),
        sender="Quillmere Facilities <facilities@example.net>",
        snippet="The north dock gate is closed for repairs until further notice.",
        poll=3,
        expect="urgent_mail",
    )


def _b64url(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def mail_date(moment: datetime) -> str:
    """A Date header in the fixed English form, whatever the locale of the process."""
    offset = moment.strftime("%z") or "+0000"
    return (
        f"{_DAYS[moment.weekday()]}, {moment.day:02d} {_MONTHS[moment.month - 1]} "
        f"{moment.year} {moment:%H:%M:%S} {offset}"
    )


def gmail_resource(item: SyntheticItem) -> dict[str, Any]:
    """A Gmail v1 message resource of a synthetic message: unread, in the inbox."""
    received = item.received or datetime.now(UTC)
    body = item.snippet
    return {
        "id": item.item_id,
        "threadId": item.item_id,
        "labelIds": ["INBOX", "UNREAD"],
        "snippet": item.snippet,
        "internalDate": str(int(received.timestamp() * 1000)),
        "payload": {
            "mimeType": "text/plain",
            "filename": "",
            "headers": [
                {"name": "From", "value": item.sender},
                {"name": "To", "value": OWNER_ADDRESS},
                {"name": "Subject", "value": item.title},
                {"name": "Date", "value": mail_date(received)},
            ],
            "body": {"size": len(body), "data": _b64url(body)},
        },
    }


def calendar_resource(item: SyntheticItem) -> dict[str, Any]:
    """A Calendar v3 event resource of a synthetic event (timed, busy)."""
    start = item.start or datetime.now(UTC)
    end = item.end or start + timedelta(hours=1)
    return {
        "id": item.item_id,
        "status": "confirmed",
        "summary": item.title,
        "description": item.description,
        "location": item.location,
        "start": {"dateTime": start.replace(microsecond=0).isoformat()},
        "end": {"dateTime": end.replace(microsecond=0).isoformat()},
    }


def google_data(version: int, items: Sequence[SyntheticItem]) -> dict[str, Any]:
    """The data file the fake Google of the broker child reads at every request."""
    return {
        "version": version,
        "events": [calendar_resource(item) for item in items if item.kind == "event"],
        "mails": [gmail_resource(item) for item in items if item.kind == "mail"],
    }


def write_google_data(path: Path, data: Mapping[str, Any]) -> None:
    """Replace the data file in one step, so that a reader never sees half of it."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=True, sort_keys=True), encoding="ascii")
    os.replace(temporary, path)


def mail_matches(resource: Mapping[str, Any], query: str) -> bool:
    """Whether a message answers one of the queries the plugin makes (a small Gmail subset).

    ``in:drafts`` lists drafts only; ``in:inbox`` the inbox; ``is:unread`` and
    ``is:starred`` need the label, and ``(is:unread OR is:starred)`` either of them. Other
    terms (``newer_than:``) are not judged: every synthetic message is recent.
    """
    labels = {str(label) for label in resource.get("labelIds") or []}
    text = query.lower()
    if "in:drafts" in text:
        return "DRAFT" in labels
    if "in:inbox" in text and "INBOX" not in labels:
        return False
    if _OR_GROUP.search(text):
        if not labels & {"UNREAD", "STARRED"}:
            return False
        text = _OR_GROUP.sub(" ", text)
    if "is:unread" in text and "UNREAD" not in labels:
        return False
    return not ("is:starred" in text and "STARRED" not in labels)


def _event_bounds(resource: Mapping[str, Any]) -> tuple[float, float] | None:
    start = resource.get("start")
    end = resource.get("end")
    if not isinstance(start, Mapping) or not isinstance(end, Mapping):
        return None
    begin = epoch(start.get("dateTime"))
    finish = epoch(end.get("dateTime"))
    if begin is None or finish is None:
        return None
    return begin, finish


def events_between(
    resources: Iterable[Mapping[str, Any]], time_min: str, time_max: str
) -> list[dict[str, Any]]:
    """Events that overlap [time_min, time_max), by start; all of them when a bound is
    missing or unreadable."""
    low, high = epoch(time_min), epoch(time_max)
    chosen: list[tuple[float, dict[str, Any]]] = []
    for resource in resources:
        bounds = _event_bounds(resource)
        if bounds is None:
            continue
        if low is not None and high is not None and not (bounds[0] < high and bounds[1] > low):
            continue
        chosen.append((bounds[0], dict(resource)))
    return [resource for _, resource in sorted(chosen, key=lambda pair: pair[0])]


# ------------------------------------------------------------------- dummy model


def request_path(path: str) -> str:
    """The path of a request without its query, cut to 120 characters."""
    return path.split("?", 1)[0][:120]


def classify_request(method: str) -> str:
    """``inference`` for a request that asks the model for an answer (any POST), else
    ``metadata`` (a model list or another lookup)."""
    return "inference" if method.upper() == "POST" else "metadata"


def wants_stream(body: bytes) -> bool:
    """Whether a chat request asks for a streamed answer. Only that flag is read."""
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return False
    return isinstance(data, dict) and data.get("stream") is True


def completion_parts(reply: str, stream: bool, created: int) -> list[bytes]:
    """The answer of the dummy model: one chat completion, or the same as an event stream."""
    if not stream:
        body = {
            "id": "m6-dummy",
            "object": "chat.completion",
            "created": created,
            "model": DUMMY_MODEL,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": reply},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        return [json.dumps(body).encode("utf-8")]
    chunks = [
        {
            "id": "m6-dummy",
            "object": "chat.completion.chunk",
            "created": created,
            "model": DUMMY_MODEL,
            "choices": [
                {
                    "index": 0,
                    "delta": {"role": "assistant", "content": reply},
                    "finish_reason": None,
                }
            ],
        },
        {
            "id": "m6-dummy",
            "object": "chat.completion.chunk",
            "created": created,
            "model": DUMMY_MODEL,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        },
    ]
    parts = [b"data: " + json.dumps(chunk).encode("utf-8") + b"\n\n" for chunk in chunks]
    parts.append(b"data: [DONE]\n\n")
    return parts


def models_body() -> bytes:
    return json.dumps(
        {
            "object": "list",
            "data": [{"id": DUMMY_MODEL, "object": "model", "context_length": CONTEXT_LENGTH}],
        }
    ).encode("utf-8")


class DummyModel:
    """TEST DOUBLE of an OpenAI-compatible model server, on loopback, for Hermes.

    Every request is answered at once with the fixed ``DUMMY_REPLY`` (a POST) or a model
    list (a GET of a path ending in ``/models``). Of each request it keeps the method, the
    path without the query and the arrival time; it never keeps or logs a body, a prompt or
    a header. A proactive run that reaches it is a model call: the veto path of the plugin
    makes none.
    """

    def __init__(self, reply: str = DUMMY_REPLY, clock: Callable[[], float] = time.time) -> None:
        self._reply = reply
        self._clock = clock
        self._lock = threading.Lock()
        self._records: list[dict[str, Any]] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    def records(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(record) for record in self._records]

    def answer(self, method: str, path: str, body: bytes) -> tuple[int, str, list[bytes]]:
        """Count one request and return its status, media type and body parts."""
        with self._lock:
            self._records.append(
                {"method": method.upper(), "path": request_path(path), "wall": self._clock()}
            )
        if method.upper() == "POST":
            stream = wants_stream(body)
            kind = "text/event-stream" if stream else "application/json"
            return 200, kind, completion_parts(self._reply, stream, int(self._clock()))
        if request_path(path).rstrip("/").endswith("/models"):
            return 200, "application/json", [models_body()]
        return 200, "application/json", [b"{}"]

    def start(self) -> int:
        model = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _serve(self) -> None:
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = 0
                body = self.rfile.read(min(max(length, 0), 4_000_000)) if length > 0 else b""
                status, kind, parts = model.answer(self.command, self.path, body)
                self.send_response(status)
                self.send_header("Content-Type", kind)
                if kind == "text/event-stream":
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.close_connection = True
                else:
                    self.send_header("Content-Length", str(sum(len(part) for part in parts)))
                self.end_headers()
                if self.command != "HEAD":
                    for part in parts:
                        self.wfile.write(part)
                    self.wfile.flush()

            do_GET = do_POST = do_HEAD = _serve

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        self._server = server
        self.port = int(server.server_address[1])
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.1},
            name="m6-dummy-model",
            daemon=True,
        )
        thread.start()
        self._thread = thread
        return self.port

    def stop(self) -> None:
        server, thread = self._server, self._thread
        self._server = self._thread = None
        if server is not None:
            with contextlib.suppress(Exception):
                server.shutdown()
            with contextlib.suppress(Exception):
                server.server_close()
        if thread is not None:
            thread.join(timeout=5.0)


def requests_in(records: Iterable[Mapping[str, Any]], start: float, end: float) -> dict[str, int]:
    """Model requests that arrived in [start, end], by class."""
    counts = {"inference": 0, "metadata": 0}
    for record in records:
        wall = record.get("wall")
        if isinstance(wall, (int, float)) and start <= wall <= end:
            counts[classify_request(str(record.get("method", "")))] += 1
    return counts


def model_summary(
    records: Sequence[Mapping[str, Any]], windows: Sequence[tuple[float, float]]
) -> dict[str, Any]:
    """Counts over every request the dummy model received, and those in no run window."""
    by_path: dict[str, int] = {}
    outside = {"inference": 0, "metadata": 0}
    for record in records:
        key = f"{record.get('method', '')} {record.get('path', '')}"
        by_path[key] = by_path.get(key, 0) + 1
        wall = record.get("wall")
        inside = isinstance(wall, (int, float)) and any(
            start <= wall <= end for start, end in windows
        )
        if not inside:
            outside[classify_request(str(record.get("method", "")))] += 1
    inference = sum(1 for r in records if classify_request(str(r.get("method", ""))) == "inference")
    return {
        "double": "DummyModel of scripts/m6_cron_check.py (a test double on loopback)",
        "requests_total": len(records),
        "inference_requests_total": inference,
        "metadata_requests_total": len(records) - inference,
        "by_method_and_path": dict(sorted(by_path.items())),
        "outside_every_run_window": outside,
        "kept_of_each_request": "method, path without query, arrival time",
        "rule": "Every POST is an inference request (a model call); a GET or HEAD is a "
        "metadata lookup (the model list Hermes reads for the context length). A run window "
        f"is from {RUN_WINDOW_BEFORE:g} s before its claim to {RUN_WINDOW_AFTER:g} s after its "
        "finish in cron/executions.db.",
    }


# --------------------------------------------------------------------- parsers


def parse_run_now_line(line: str) -> dict[str, str]:
    """The name to id pairs of an ``A3_RUN_NOW_JOBS=`` line; malformed entries are left out."""
    _, separator, value = line.strip().partition("=")
    pairs: dict[str, str] = {}
    if not separator:
        return pairs
    for entry in value.split(","):
        name, mark, job_id = (part.strip() for part in entry.partition("="))
        if mark and name and _JOB_ID.fullmatch(job_id):
            pairs[name] = job_id
    return pairs


def parse_register_output(text: str) -> dict[str, Any]:
    """What one ``python -m a3_state register --print-run-now-env`` printed.

    The JSON log lines of the registration (``kind: registration``) and the last line,
    ``A3_RUN_NOW_JOBS=...``.
    """
    report: dict[str, Any] = {
        "jobs": {},
        "summary": None,
        "errors": [],
        "delivery_target": None,
        "run_now_line": "",
        "run_now_jobs": {},
    }
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(RUN_NOW_VARIABLE + "="):
            report["run_now_line"] = line
            report["run_now_jobs"] = parse_run_now_line(line)
            continue
        entry = json_object(line)
        if entry is None or entry.get("kind") != "registration":
            continue
        event = entry.get("event")
        if event == "job":
            name = str(entry.get("job", ""))
            if entry.get("action") == "error":
                report["errors"].append(
                    {
                        "job": name,
                        "stage": _text(entry.get("stage"), 40),
                        "error_type": _text(entry.get("error_type"), 80),
                    }
                )
            if name in PROACTIVE_JOBS:
                report["jobs"][name] = {
                    "action": _text(entry.get("action"), 40),
                    "job_id": _text(entry.get("job_id"), 40),
                }
        elif event == "summary":
            report["summary"] = {
                key: entry.get(key)
                for key in ("outcome", "created", "updated", "unchanged", "removed", "errors")
            }
        elif event == "delivery_target":
            report["delivery_target"] = _text(entry.get("mode"), 40)
    return report


def job_view(job: Mapping[str, Any]) -> dict[str, Any]:
    """The authored and scheduling fields of one Hermes job record; the prompt as a digest."""
    schedule = job.get("schedule")
    if isinstance(schedule, Mapping):
        expression = str(schedule.get("expr") or schedule.get("display") or "")
    else:
        expression = str(schedule or "")
    prompt = job.get("prompt") if isinstance(job.get("prompt"), str) else ""
    return {
        "id": _text(job.get("id"), 40),
        "name": _text(job.get("name"), 80),
        "schedule": expression,
        "timezone": job.get("timezone"),
        "deliver": job.get("deliver"),
        "prompt_sha256": sha16(str(prompt)),
        "prompt_chars": len(str(prompt)),
        "catch_up": job.get("catch_up"),
        "grace_minutes": job.get("grace_minutes"),
        "script": job.get("script"),
        "no_agent": job.get("no_agent"),
        "enabled": job.get("enabled"),
        "state": job.get("state"),
        "next_run_at": job.get("next_run_at"),
    }


def parse_component_lines(text: str, component: str) -> list[dict[str, Any]]:
    """JSON log lines of one component in a log text; the same line twice counts once."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in text.splitlines():
        entry = json_object(raw)
        if entry is None or entry.get("component") != component:
            continue
        key = json.dumps(entry, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        found.append(entry)
    return found


def plugin_line_view(line: Mapping[str, Any]) -> dict[str, Any]:
    """The fields of a plugin job_run line that the result keeps."""
    view = {key: line[key] for key in PLUGIN_LINE_KEYS if key in line}
    view["function_named"] = function_of(line)
    return view


def function_of(line: Mapping[str, Any]) -> str:
    """The job function a plugin line names (the first of ``FUNCTION_KEYS``); "" without."""
    for key in FUNCTION_KEYS:
        value = line.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:200]
    return ""


def log_time(day: str, clock: str, millis: str, zone: ZoneInfo) -> float | None:
    """Epoch seconds of a Hermes log time stamp, read in the zone the gateway ran in."""
    try:
        moment = datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=zone)
    except ValueError:
        return None
    return moment.timestamp() + int(millis) / 1000.0


def hermes_skip_lines(texts: Iterable[str], zone: ZoneInfo) -> list[dict[str, Any]]:
    """The lines in which Hermes says that a cron reply was silent and not delivered.

    ``Job '<id>': agent returned [SILENT] ... skipping delivery`` (cron/scheduler.py
    ``_save_compose_deliver``). The same line in the gateway log and in agent.log counts
    once.
    """
    found: dict[tuple[str, float], dict[str, Any]] = {}
    for text in texts:
        for match in _SKIP_LINE.finditer(text):
            stamp, millis, job_id = match.group(1), match.group(2), match.group(3)
            day, clock = stamp.split(" ")
            wall = log_time(day, clock, millis, zone)
            if wall is not None:
                found[(job_id, wall)] = {"job_id": job_id, "wall": wall}
    return sorted(found.values(), key=lambda line: float(line["wall"]))


def scheduler_started(texts: Iterable[str], zone: ZoneInfo) -> float | None:
    """When the gateway's cron ticker started (its first tick runs at once); None when no
    log line says so. The earliest such line counts."""
    times: list[float] = []
    for text in texts:
        for match in _SCHEDULER_START_LINE.finditer(text):
            day, clock = match.group(1).split(" ")
            wall = log_time(day, clock, match.group(2), zone)
            if wall is not None:
                times.append(wall)
    return min(times) if times else None


def response_of_output(text: str) -> str | None:
    """The reply in a Hermes cron output document; None when it holds none.

    The document frames the prompt and the reply with their lengths (cron/scheduler.py
    ``run_job``; read like ``_archive_answer`` of cron/scheduler_prompt.py). An older
    document without frames is cut at its last ``## Response`` heading.
    """
    prompt = _PROMPT_FRAME.search(text)
    if prompt is not None:
        start = prompt.end() + int(prompt.group(1)) + 2
        frame = _RESPONSE_FRAME.match(text, start)
        if frame is not None:
            size = int(frame.group(1))
            body = text[frame.end() : frame.end() + size]
            if len(body) == size:
                return body
    marker = "## Response"
    if marker in text:
        return text.rpartition(marker)[2].strip()
    return None


def _edge_trimmed(text: str) -> str:
    return text.strip().strip(".!:;,").strip()


def is_silent(text: str | None) -> bool:
    """Whether Hermes would take a cron reply for silence (ASCII markers only).

    The reply starts with ``[SILENT]``, or the whole reply, its first line or its last line
    is a marker (gateway/response_filters.py ``is_autonomous_silence_response``). The
    Hermes log line read by ``hermes_skip_lines`` is the evidence of what Hermes decided;
    this rule only reads the saved reply the same way.
    """
    stripped = text.strip() if isinstance(text, str) else ""
    if not stripped:
        return False
    if stripped.upper().startswith(SILENT_PREFIX):
        return True
    lines = [line for line in stripped.splitlines() if line.strip()]
    candidates = (stripped, lines[0], lines[-1])
    return any(_edge_trimmed(candidate).upper() in SILENT_MARKERS for candidate in candidates)


# ---------------------------------------------------------------------- readers

_TABLES: frozenset[str] = frozenset({"executions", "deliveries"})


def read_rows(path: Path, table: str) -> list[dict[str, Any]] | None:
    """Every row of one Hermes cron table, read-only (``mode=ro``); None when the database
    is absent or cannot be read. Nothing is created when it is absent."""
    if table not in _TABLES or not path.is_file():
        return None
    uri = f"file:{urllib.parse.quote(str(path))}?mode=ro"
    try:
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as database:
            database.row_factory = sqlite3.Row
            rows = database.execute(f"select * from {table}").fetchall()  # noqa: S608
    except sqlite3.Error:
        return None
    return [dict(row) for row in rows]


def read_outputs(folder: Path, job_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    """The local delivery output of each job: ``cron/output/<job id>/*.md`` of the home.

    Per file: its name, its write time (the local delivery time of this run) and the reply
    it holds.
    """
    outputs: dict[str, list[dict[str, Any]]] = {}
    for job_id in job_ids:
        rows: list[dict[str, Any]] = []
        directory = folder / job_id
        try:
            files = sorted(path for path in directory.glob("*.md") if path.is_file())
        except OSError:
            files = []
        for path in files:
            try:
                written = path.stat().st_mtime
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            rows.append({"name": path.name, "wall": written, "response": response_of_output(text)})
        outputs[job_id] = rows
    return outputs


def read_ledger(folder: Path) -> dict[str, list[dict[str, Any]]]:
    """The records of the plugin ledgers, by stream; a torn or invalid line is skipped."""
    streams: dict[str, list[dict[str, Any]]] = {"activity": [], "deliveries": []}
    try:
        files = sorted(path for path in folder.glob("*.jsonl") if path.is_file())
    except OSError:
        files = []
    for path in files:
        match = _LEDGER_FILE.match(path.name)
        if match is None:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for raw in text.splitlines():
            try:
                value = json.loads(raw)
            except ValueError:
                continue
            if isinstance(value, dict):
                streams[match.group(1)].append(value)
    return streams


def read_texts(paths: Iterable[Path]) -> list[str]:
    texts: list[str] = []
    for path in paths:
        with contextlib.suppress(OSError):
            texts.append(path.read_text(encoding="utf-8", errors="replace"))
    return texts


# ------------------------------------------------------------------- runs, polls


def _activity_view(record: Mapping[str, Any]) -> dict[str, Any]:
    return {key: record[key] for key in ACTIVITY_KEYS if key in record}


def _ledger_view(record: Mapping[str, Any]) -> dict[str, Any]:
    keep = ("kind", "alert_kind", "event_key", "title", "trigger", "catch_up", "marker", "id")
    view = {key: record[key] for key in keep if key in record}
    if isinstance(record.get("text"), str):
        view["text_chars"] = len(record["text"])
    return view


def build_runs(
    executions: Sequence[Mapping[str, Any]],
    jobs: Mapping[str, str],
    *,
    plugin_lines: Sequence[Mapping[str, Any]],
    outputs: Mapping[str, Sequence[Mapping[str, Any]]],
    deliveries: Sequence[Mapping[str, Any]] | None,
    skip_lines: Sequence[Mapping[str, Any]],
    model_records: Sequence[Mapping[str, Any]],
    ledger: Mapping[str, Sequence[Mapping[str, Any]]],
    until: float | None = None,
) -> list[dict[str, Any]]:
    """One row per run of the three jobs: the Hermes execution joined with what it left.

    ``jobs`` maps a job id to its name. A run is matched to its plugin line and its
    ledger records by execution id, to its output document and the Hermes silence line
    by job id and time, and to the model requests by time. A run claimed after ``until``
    (the end of the check) is left out.
    """
    lines = {
        str(line.get("executionId") or line.get("execution_id") or ""): line
        for line in plugin_lines
        if line.get("kind", "job_run") == "job_run"
    }
    activity = {
        str(record.get("execution_id") or ""): record
        for record in ledger.get("activity", [])
        if record.get("kind") == "job_run"
    }
    records_of: dict[str, list[Mapping[str, Any]]] = {}
    for record in ledger.get("deliveries", []):
        if record.get("kind") in (*DELIVERY_KINDS, "new_event"):
            records_of.setdefault(str(record.get("execution_id") or ""), []).append(record)
    queued = {str(row.get("execution_id") or ""): row for row in deliveries or []}
    used_outputs: set[tuple[str, str]] = set()
    runs: list[dict[str, Any]] = []
    rows = sorted(
        (row for row in executions if str(row.get("job_id")) in jobs),
        key=lambda row: (str(row.get("claimed_at") or ""), str(row.get("id") or "")),
    )
    for row in rows:
        execution_id = str(row.get("id") or "")
        job_id = str(row.get("job_id"))
        status = str(row.get("status") or "")
        claimed = epoch(row.get("claimed_at"))
        started = epoch(row.get("started_at"))
        finished = epoch(row.get("finished_at"))
        if until is not None and claimed is not None and claimed > until:
            continue
        if status == MISSED_STATE:
            continue
        begin = started if started is not None else claimed
        end = finished if finished is not None else (begin + 600.0 if begin else None)
        output = _match_output(outputs.get(job_id, []), job_id, begin, end, used_outputs)
        response = output.get("response") if output else None
        skipped = any(
            str(line.get("job_id")) == job_id
            and begin is not None
            and end is not None
            and begin - 1.0 <= float(line["wall"]) <= end + 5.0
            for line in skip_lines
        )
        window = (
            ((claimed or begin or 0.0) - RUN_WINDOW_BEFORE, (end or 0.0) + RUN_WINDOW_AFTER)
            if begin is not None and end is not None
            else None
        )
        counts = requests_in(model_records, *window) if window else {"inference": 0, "metadata": 0}
        silent = is_silent(response)
        answered = status == "completed" and isinstance(response, str) and bool(response.strip())
        delivered = answered and not silent and not skipped
        plugin_line = lines.get(execution_id)
        activity_record = activity.get(execution_id)
        scheduled = row.get("scheduled_instant")
        runs.append(
            {
                "execution_id": execution_id,
                "job": jobs[job_id],
                "job_id": job_id,
                "hermes_source": row.get("source"),
                "status": status,
                "error": _text(row.get("error"), 200) or None,
                "scheduled_instant": scheduled,
                "trigger_expected": TRIGGER_RUN_NOW
                if scheduled in (None, "")
                else TRIGGER_SCHEDULE,
                "claimed_epoch": claimed,
                "started_epoch": started,
                "finished_epoch": finished,
                "claimed_utc": utc(claimed),
                "started_utc": utc(started),
                "finished_utc": utc(finished),
                "duration_seconds": _rounded(finished - started)
                if finished is not None and started is not None
                else None,
                "hermes_delivery_outcome": row.get("delivery_outcome"),
                "deliveries_db_row": _text(queued[execution_id].get("status"), 40)
                if execution_id in queued
                else None,
                "output_file": output.get("name") if output else None,
                "local_delivery_epoch": output.get("wall") if output else None,
                "local_delivery_utc": utc(output.get("wall")) if output else None,
                "response_chars": len(response) if isinstance(response, str) else None,
                "response_text": response[:MAX_TEXT_CHARS] if isinstance(response, str) else None,
                "response_is_dummy_reply": isinstance(response, str)
                and response.strip() == DUMMY_REPLY,
                "response_silent": silent,
                "hermes_logged_silent_skip": skipped,
                "delivered": delivered,
                "model_window": [utc(window[0]), utc(window[1])] if window else None,
                "model_inference_requests": counts["inference"],
                "model_metadata_requests": counts["metadata"],
                "plugin_line": plugin_line_view(plugin_line) if plugin_line is not None else None,
                "activity_record": _activity_view(activity_record)
                if activity_record is not None
                else None,
                "ledger_records": [_ledger_view(item) for item in records_of.get(execution_id, [])],
            }
        )
    return runs


def _match_output(
    files: Sequence[Mapping[str, Any]],
    job_id: str,
    begin: float | None,
    end: float | None,
    used: set[tuple[str, str]],
) -> Mapping[str, Any] | None:
    """The output document a run wrote: the unused file of its job written during the run
    (1 s before its start to 5 s after its finish), nearest to the finish."""
    if begin is None or end is None:
        return None
    best: Mapping[str, Any] | None = None
    for item in files:
        wall = item.get("wall")
        key = (job_id, str(item.get("name")))
        if key in used or not isinstance(wall, (int, float)):
            continue
        if not begin - 1.0 <= wall <= end + 5.0:
            continue
        if best is None or abs(wall - end) < abs(float(best["wall"]) - end):
            best = item
    if best is not None:
        used.add((job_id, str(best.get("name"))))
    return best


def watcher_polls(
    runs: Sequence[Mapping[str, Any]],
    changes: Sequence[Mapping[str, Any]],
    items: Sequence[SyntheticItem],
    executions: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """The watcher runs in slot order, with what each found and what was changed before it.

    For every poll: its slot minute (the scheduled instant), the start offset after that
    minute, the run time, the slots skipped since the poll before, the data change made
    before it (and whether it was made before the poll started), the items it was expected
    to report and the ledger records it wrote.
    """
    watcher = [run for run in runs if run.get("job") == WATCHER_JOB]
    watcher.sort(key=lambda run: epoch(run.get("scheduled_instant")) or 0.0)
    missed = [
        epoch(row.get("scheduled_instant"))
        for row in executions
        if row.get("status") == MISSED_STATE
    ]
    polls: list[dict[str, Any]] = []
    previous_slot: float | None = None
    for index, run in enumerate(watcher, start=1):
        slot = epoch(run.get("scheduled_instant"))
        started = run.get("started_epoch")
        skipped: int | None = None
        if slot is not None and previous_slot is not None:
            skipped = max(0, round((slot - previous_slot) / SLOT_SECONDS) - 1)
        missed_between = sum(
            1
            for value in missed
            if value is not None
            and previous_slot is not None
            and slot is not None
            and previous_slot < value < slot
        )
        change = next((c for c in changes if c.get("for_poll") == index), None)
        expected = [item for item in items if item.poll == index]
        records = run.get("ledger_records") or []
        found = []
        for item in expected:
            match = next(
                (
                    record
                    for record in records
                    if item.item_id in str(record.get("event_key", ""))
                    and (
                        record.get("kind") == item.expect or record.get("alert_kind") == item.expect
                    )
                ),
                None,
            )
            found.append(
                {
                    "item_id": item.item_id,
                    "expected_record": item.expect,
                    "found": match is not None,
                }
            )
        change_before = None
        if change is not None and isinstance(started, (int, float)):
            written = change.get("written_epoch")
            change_before = isinstance(written, (int, float)) and written < started
        polls.append(
            {
                "index": index,
                "execution_id": run.get("execution_id"),
                "slot_utc": utc(slot),
                "slot_minute": datetime.fromtimestamp(slot, UTC).strftime("%H:%M")
                if slot is not None
                else None,
                "start_offset_seconds": _rounded(started - slot)
                if isinstance(started, (int, float)) and slot is not None
                else None,
                "duration_seconds": run.get("duration_seconds"),
                "slots_skipped_before": skipped,
                "missed_rows_before": missed_between,
                "status": run.get("status"),
                "delivered": run.get("delivered"),
                "response_silent": run.get("response_silent"),
                "hermes_logged_silent_skip": run.get("hermes_logged_silent_skip"),
                "plugin_outcome": (run.get("plugin_line") or {}).get("outcome"),
                "plugin_items": (run.get("plugin_line") or {}).get("items"),
                "change_made_before": change.get("summary") if change else None,
                "change_written_before_start": change_before,
                "expected_items": found,
                "ledger_records": records,
                "model_inference_requests": run.get("model_inference_requests"),
            }
        )
        if slot is not None:
            previous_slot = slot
    return polls


# --------------------------------------------------------------------- verdicts


@dataclass
class Evidence:
    """Everything the verdicts are computed from."""

    runs: list[dict[str, Any]] = field(default_factory=list)
    polls: list[dict[str, Any]] = field(default_factory=list)
    run_now: list[dict[str, Any]] = field(default_factory=list)
    registration: dict[str, Any] = field(default_factory=dict)
    switch: dict[str, Any] = field(default_factory=dict)
    ledger: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    broker: dict[str, Any] | None = None
    operator_lines: list[dict[str, Any]] = field(default_factory=list)
    briefing_slot_epoch: float | None = None
    items: list[SyntheticItem] = field(default_factory=list)
    lead_item_id: str = "m6-lead-1"
    scheduler_started_epoch: float | None = None


def verdict(
    passed: bool | None, rule: str, *, gating: bool = True, **detail: Any
) -> dict[str, Any]:
    """One verdict: True, False or None (not shown), its rule in words and its detail."""
    return {"pass": passed, "gating": gating, "rule": rule, "detail": detail}


def registration_report(
    first: Mapping[str, Any],
    second: Mapping[str, Any],
    jobs_after_first: Sequence[Mapping[str, Any]] | None,
    jobs_after_second: Sequence[Mapping[str, Any]] | None,
) -> dict[str, Any]:
    """The facts of the two registrations and whether the second changed anything."""
    ids_first = {
        name: (first.get("jobs") or {}).get(name, {}).get("job_id") for name in PROACTIVE_JOBS
    }
    ids_second = {
        name: (second.get("jobs") or {}).get(name, {}).get("job_id") for name in PROACTIVE_JOBS
    }
    summary_first = first.get("summary") or {}
    summary_second = second.get("summary") or {}
    names_after = [str(job.get("name")) for job in jobs_after_second or []]
    run_now = second.get("run_now_jobs") or {}
    checks = {
        "first_created_three_jobs": summary_first.get("created") == 3
        and summary_first.get("errors") == 0,
        "second_changed_nothing": summary_second.get("created") == 0
        and summary_second.get("updated") == 0
        and summary_second.get("removed") == 0
        and summary_second.get("errors") == 0
        and summary_second.get("unchanged") == 3,
        "job_ids_stable": all(
            isinstance(ids_first[name], str)
            and _JOB_ID.fullmatch(str(ids_first[name])) is not None
            and ids_first[name] == ids_second[name]
            for name in PROACTIVE_JOBS
        ),
        "run_now_line_stable": bool(first.get("run_now_line"))
        and first.get("run_now_line") == second.get("run_now_line")
        and all(run_now.get(name) == ids_second[name] for name in RUN_NOW_JOBS),
        "store_unchanged_by_the_second": jobs_after_first is not None
        and jobs_after_second is not None
        and _sorted_views(jobs_after_first) == _sorted_views(jobs_after_second),
        "one_job_per_name": all(names_after.count(name) == 1 for name in PROACTIVE_JOBS),
    }
    return {
        "command": "python -m a3_state register --print-run-now-env (Hermes interpreter, src "
        "on PYTHONPATH)",
        "first": dict(first),
        "second": dict(second),
        "job_ids_first": ids_first,
        "job_ids_second": ids_second,
        "jobs_after_second": list(jobs_after_second or []),
        "checks": checks,
        "idempotent": all(checks.values()),
    }


def _sorted_views(jobs: Sequence[Mapping[str, Any]]) -> list[str]:
    return sorted(json.dumps(dict(job), sort_keys=True, default=str) for job in jobs)


def switch_report(
    deployed: Sequence[Mapping[str, Any]] | None,
    switched: Sequence[Mapping[str, Any]] | None,
    briefing_slot: datetime | None,
) -> dict[str, Any]:
    """The deployed settings of the jobs, the settings of this run, and whether they hold."""

    def by_name(jobs: Sequence[Mapping[str, Any]] | None) -> dict[str, Mapping[str, Any]]:
        return {
            str(job.get("name")): job for job in jobs or [] if job.get("name") in PROACTIVE_JOBS
        }

    before, after = by_name(deployed), by_name(switched)
    checks = {
        "every_job_delivers_locally": len(after) == 3
        and all(job.get("deliver") == LOCAL_TARGET for job in after.values()),
        "watcher_every_minute": after.get(WATCHER_JOB, {}).get("schedule") == RUN_WATCHER_SCHEDULE,
        "deployed_watcher_every_5_minutes": before.get(WATCHER_JOB, {}).get("schedule")
        == DEPLOYED_WATCHER_SCHEDULE,
        "briefing_at_the_chosen_slot": briefing_slot is not None
        and after.get(BRIEFING_JOB, {}).get("schedule") == cron_of(briefing_slot),
        "ids_unchanged": all(
            name in before and before[name].get("id") == after.get(name, {}).get("id")
            for name in PROACTIVE_JOBS
        ),
    }
    return {
        "method": "a3_state.registration.HermesCronApi.update_job (cron.jobs.update_job of "
        "Hermes) in a child process under the Hermes interpreter, before the gateway starts",
        "deployed": {
            name: {"schedule": job.get("schedule"), "deliver": job.get("deliver")}
            for name, job in before.items()
        },
        "for_this_run": {
            name: {"schedule": job.get("schedule"), "deliver": job.get("deliver")}
            for name, job in after.items()
        },
        "checks": checks,
        "ok": all(checks.values()),
    }


def _finished(runs: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [run for run in runs if run.get("status") in FINISHED_STATES]


def verdict_registration(evidence: Evidence) -> dict[str, Any]:
    report = evidence.registration
    if not report:
        return verdict(None, "registration was not run", checks={})
    return verdict(
        bool(report.get("idempotent")),
        "The first registration in the fresh home creates the three jobs; the second "
        "creates, updates and removes nothing, reports the three as unchanged, prints the "
        "same run-now line with the briefing and recap ids, and leaves every authored and "
        "scheduling field of the Hermes store as it was (carried M5 row 17).",
        checks=report.get("checks"),
    )


def verdict_switch(evidence: Evidence) -> dict[str, Any]:
    report = evidence.switch
    if not report:
        return verdict(None, "the jobs were not switched for the run", checks={})
    return verdict(
        bool(report.get("ok")),
        "For this run only the three jobs deliver locally (Hermes local delivery) and the "
        "watcher runs every minute; the deployed definitions are every 5 minutes and "
        "Telegram. The ids do not change and the briefing runs at the chosen slot.",
        checks=report.get("checks"),
    )


def verdict_triggers(evidence: Evidence) -> dict[str, Any]:
    runs = _finished(evidence.runs)
    rows = []
    for run in runs:
        line = run.get("plugin_line") or {}
        record = run.get("activity_record") or {}
        expected = run.get("trigger_expected")
        path = record.get("operator_path")
        path_ok = path == OPERATOR_PATH_RUN_NOW if expected == TRIGGER_RUN_NOW else not path
        rows.append(
            {
                "execution_id": run.get("execution_id"),
                "job": run.get("job"),
                "scheduled_instant": run.get("scheduled_instant"),
                "trigger_expected": expected,
                "log_line_source": line.get("source"),
                "log_line_trigger": line.get("trigger"),
                "log_line_operator_path": line.get("operatorPath"),
                "activity_source": record.get("source"),
                "activity_trigger": record.get("trigger"),
                "activity_operator_path": record.get("operator_path"),
                "ok": line.get("source") == SOURCE_CRON
                and line.get("trigger") == expected
                and record.get("source") == SOURCE_CRON
                and record.get("trigger") == expected
                and path_ok,
            }
        )
    passed: bool | None = all(row["ok"] for row in rows) if rows else None
    return verdict(
        passed,
        "Every proactive run that finished has a plugin job_run log line and an activity "
        "job_run record, both with source cron and the trigger that the Hermes execution "
        "implies: run_now when its scheduled_instant is empty, schedule otherwise; the "
        "activity record carries the operator path api_jobs_run for a run-now and an empty "
        "one for a scheduled run.",
        runs=rows,
    )


def verdict_same_function(evidence: Evidence) -> dict[str, Any]:
    runs = _finished(evidence.runs)
    named = {
        str(run.get("execution_id")): function_of(run.get("plugin_line") or {}) for run in runs
    }
    triggers = {str(run.get("trigger_expected")) for run in runs}
    functions = set(named.values())
    shown = bool(runs) and {TRIGGER_RUN_NOW, TRIGGER_SCHEDULE} <= triggers
    passed: bool | None
    if not shown:
        passed = None
    else:
        passed = len(functions) == 1 and "" not in functions
    return verdict(
        passed,
        "The plugin line of every finished run, scheduled and run-now, names the same job "
        f"function (field {FUNCTION_KEYS[0]}, or one of {', '.join(FUNCTION_KEYS[1:])}); at "
        "least one run of each trigger is needed.",
        functions=sorted(functions),
        triggers_seen=sorted(triggers),
        by_execution=named,
    )


def verdict_zero_model_calls(evidence: Evidence) -> dict[str, Any]:
    runs = _finished(evidence.runs)
    rows = [
        {
            "execution_id": run.get("execution_id"),
            "job": run.get("job"),
            "inference_requests": run.get("model_inference_requests"),
            "metadata_requests": run.get("model_metadata_requests"),
            "reply_is_the_dummy_reply": run.get("response_is_dummy_reply"),
        }
        for run in runs
    ]
    passed: bool | None = None
    if rows:
        passed = all(
            row["inference_requests"] == 0 and not row["reply_is_the_dummy_reply"] for row in rows
        )
    return verdict(
        passed,
        "No finished proactive run made a model request: 0 inference requests (POST) reached "
        "the dummy model in its window, and no reply is the dummy model's text. Metadata "
        "lookups (GET of the model list) are counted apart and are no model call.",
        runs=rows,
        inference_total=sum(int(row["inference_requests"] or 0) for row in rows),
    )


def verdict_texts(evidence: Evidence) -> dict[str, Any]:
    by_id = {str(run.get("execution_id")): run for run in evidence.runs}
    rows: list[dict[str, Any]] = []
    delivered_without_record: list[str] = []
    for record in evidence.ledger.get("deliveries", []):
        kind = record.get("kind")
        if kind not in (*DELIVERY_KINDS, "new_event"):
            continue
        run = by_id.get(str(record.get("execution_id") or ""))
        if run is None or not run.get("delivered"):
            continue
        text = record.get("text")
        response = run.get("response_text")
        if kind == "new_event" and not (isinstance(text, str) and text.strip()):
            # A new-event record of an older plugin holds no line: its title must be named
            # in the message of its run.
            title = record.get("title")
            if not isinstance(title, str) or not title.strip() or not isinstance(response, str):
                ok, how = False, "missing title"
            else:
                ok, how = title.strip() in response, "title named in the delivered message"
        elif not isinstance(text, str) or not isinstance(response, str):
            ok, how = False, "missing text"
        elif kind in ("briefing", "recap"):
            ok, how = text.strip() == response.strip(), "equal"
        elif record.get("shown") is False:
            # The message counted this item instead of showing it (it keeps to 1,500
            # characters); the record keeps its line and says so.
            ok, how = "not shown here" in response, "counted in the delivered message"
        else:
            ok, how = text.strip() in response, "contained in the delivered message"
        rows.append(
            {
                "execution_id": run.get("execution_id"),
                "kind": kind,
                "alert_kind": record.get("alert_kind"),
                "rule": how,
                "ok": ok,
                "exactly_equal": isinstance(text, str) and text == response,
            }
        )
    for run in evidence.runs:
        if run.get("delivered") and not run.get("ledger_records"):
            delivered_without_record.append(str(run.get("execution_id")))
    compared = [row for row in rows if row["kind"] in ("briefing", "recap")]
    passed: bool | None = None
    if compared:
        passed = all(row["ok"] for row in rows) and not delivered_without_record
    elif delivered_without_record:
        passed = False
    return verdict(
        passed,
        "For every deliveries-ledger record of a run that delivered, the ledger text is the "
        "delivered text: a briefing or recap record equals the reply Hermes kept in its "
        "local delivery output (white space at the ends aside, which Hermes strips from a "
        "hook's block message); an alert line is contained in the watcher message of its "
        "run, and the title of a new-event record (which holds no text) is named in it. "
        "Every delivering run has a ledger record. At least one briefing or recap must be "
        "compared.",
        records=rows,
        delivering_runs_without_a_ledger_record=delivered_without_record,
    )


def verdict_run_now(evidence: Evidence) -> dict[str, Any]:
    rows = []
    for post in evidence.run_now:
        job = post.get("job")
        posted = post.get("post_epoch")
        candidates = [
            run
            for run in evidence.runs
            if run.get("job") == job
            and run.get("trigger_expected") == TRIGGER_RUN_NOW
            and isinstance(posted, (int, float))
            and isinstance(run.get("claimed_epoch"), (int, float))
            and float(run["claimed_epoch"]) >= posted - 1.0
        ]
        logged = any(
            line.get("kind") == "run_now" and line.get("job") == job
            for line in evidence.operator_lines
        )
        run = candidates[0] if candidates else None
        rows.append(
            {
                "job": job,
                "operator_http_status": post.get("http_status"),
                "operator_reply_status": post.get("reply_status"),
                "operator_logged_run_now": logged,
                "run_now_executions_after_the_post": len(candidates),
                "execution_id": run.get("execution_id") if run else None,
                "hermes_source": run.get("hermes_source") if run else None,
                "delivered": bool(run and run.get("delivered")),
                "ok": post.get("http_status") == 202
                and post.get("reply_status") == "enqueued"
                and logged
                and len(candidates) == 1
                and bool(run and run.get("delivered")),
            }
        )
    passed: bool | None = None
    if len(rows) == len(RUN_NOW_JOBS):
        passed = all(row["ok"] for row in rows)
    return verdict(
        passed,
        "For the briefing and the recap: the operator endpoint answers the run-now request "
        "with 202 enqueued and logs a run_now line; Hermes then runs that job exactly once "
        "with no scheduled instant (POST /api/jobs/<id>/run, trigger_job, next tick) and the "
        "run delivers (T-PRO-07, T-PRO-12).",
        jobs=rows,
    )


def verdict_latency(evidence: Evidence) -> dict[str, Any]:
    rows = []
    for post in evidence.run_now:
        posted = post.get("post_epoch")
        run = next(
            (
                run
                for run in evidence.runs
                if run.get("job") == post.get("job")
                and run.get("trigger_expected") == TRIGGER_RUN_NOW
                and isinstance(posted, (int, float))
                and isinstance(run.get("claimed_epoch"), (int, float))
                and float(run["claimed_epoch"]) >= posted - 1.0
            ),
            None,
        )
        delivered = run.get("local_delivery_epoch") if run else None
        started = run.get("started_epoch") if run else None
        finished = run.get("finished_epoch") if run else None
        claimed = run.get("claimed_epoch") if run else None

        def since(moment: object, origin: object = posted) -> float | None:
            if isinstance(moment, (int, float)) and isinstance(origin, (int, float)):
                return round(float(moment) - float(origin), 3)
            return None

        seconds = since(delivered)
        rows.append(
            {
                "job": post.get("job"),
                "post_utc": post.get("post_utc"),
                "execution_claimed_utc": utc(claimed) if isinstance(claimed, float) else None,
                "execution_started_utc": utc(started) if isinstance(started, float) else None,
                "execution_finished_utc": utc(finished) if isinstance(finished, float) else None,
                "local_delivery_utc": utc(delivered) if isinstance(delivered, float) else None,
                **tick_phase(posted, evidence),
                "tick_wait_seconds": since(claimed),
                "post_to_start_seconds": since(started),
                "post_to_finish_seconds": since(finished),
                "post_to_delivery_seconds": seconds,
                "within_120_s": seconds is not None and seconds <= RUN_NOW_LIMIT_SECONDS,
            }
        )
    passed: bool | None = None
    if rows and all(row["post_to_delivery_seconds"] is not None for row in rows):
        passed = all(row["within_120_s"] for row in rows)
    return verdict(
        passed,
        "Informational offline: the time from the run-now request to the local delivery of "
        "its run, compared with the 120 s of T-PRO-07. A request waits for the next "
        f"scheduler tick ({SLOT_SECONDS:g} s apart; tick_wait_seconds is that wait): a "
        "request made before the scheduler started runs in its first tick (the best case), "
        "a request made just after a tick waits almost a whole interval (about the worst "
        "case). The deployed Telegram delivery is measured in M8.",
        gating=False,
        scheduler_started_utc=utc(evidence.scheduler_started_epoch),
        jobs=rows,
    )


def tick_phase(posted: object, evidence: Evidence) -> dict[str, Any]:
    """Where a run-now request fell in the tick cycle of the scheduler.

    ``posted_before_the_scheduler_started``: the request came before the ticker started
    (None when the start was not logged). ``seconds_after_a_tick``: the time since the last
    tick at which a run of the three jobs was claimed, when that tick lies less than one
    interval before the request (else None: no run shows where the tick before it was).
    """
    if not isinstance(posted, (int, float)):
        return {"posted_before_the_scheduler_started": None, "seconds_after_a_tick": None}
    start = evidence.scheduler_started_epoch
    claims = [
        float(run["claimed_epoch"])
        for run in evidence.runs
        if isinstance(run.get("claimed_epoch"), (int, float))
        and posted - SLOT_SECONDS < float(run["claimed_epoch"]) <= posted
    ]
    return {
        "posted_before_the_scheduler_started": None if start is None else posted < start,
        "seconds_after_a_tick": round(posted - max(claims), 3) if claims else None,
    }


def verdict_scheduled_briefing(evidence: Evidence) -> dict[str, Any]:
    slot = evidence.briefing_slot_epoch
    runs = [
        run
        for run in evidence.runs
        if run.get("job") == BRIEFING_JOB and run.get("trigger_expected") == TRIGGER_SCHEDULE
    ]
    at_slot = [
        run for run in runs if slot is not None and epoch(run.get("scheduled_instant")) == slot
    ]
    passed: bool | None = None
    if slot is not None and at_slot:
        passed = all(run.get("delivered") is True for run in at_slot) and len(at_slot) == 1
    elif slot is not None and runs:
        passed = False
    return verdict(
        passed,
        "The briefing registered for a slot 2 to 3 minutes ahead runs once on its schedule "
        "during the check (scheduled_instant at that slot) and delivers.",
        slot_utc=utc(slot),
        scheduled_briefing_runs=[run.get("execution_id") for run in runs],
        runs_at_the_slot=[run.get("execution_id") for run in at_slot],
    )


def verdict_change_polls(evidence: Evidence) -> dict[str, Any]:
    polls = evidence.polls[:CHANGE_POLLS]
    rows = []
    for poll in polls:
        expected = poll.get("expected_items") or []
        rows.append(
            {
                "index": poll.get("index"),
                "slot_utc": poll.get("slot_utc"),
                "slots_skipped_before": poll.get("slots_skipped_before"),
                "missed_rows_before": poll.get("missed_rows_before"),
                "delivered": poll.get("delivered"),
                "change_written_before_start": poll.get("change_written_before_start"),
                "expected_items_found": all(item.get("found") for item in expected)
                and bool(expected),
            }
        )
    passed: bool | None = None
    if len(polls) == CHANGE_POLLS:
        # The first poll has no poll before it; each later one must follow in the next slot.
        consecutive = all(
            row["slots_skipped_before"] == 0 and not row["missed_rows_before"] for row in rows[1:]
        )
        passed = consecutive and all(
            row["delivered"] is True
            and row["change_written_before_start"] is True
            and row["expected_items_found"]
            for row in rows
        )
    elif _watcher_ran(evidence):
        # The watcher ran, but the polls stopped before the third: its bound passed.
        passed = False
    return verdict(
        passed,
        "3 of 3 consecutive watcher polls with a change: each was preceded by one new event "
        "or urgent message (written before the poll started), fired in the slot right after "
        "the poll before (0 skipped slots, no missed row), and delivered a message whose "
        "ledger records name the added item (IMPLEMENTATION_PLAN section 3.6, owed in M6).",
        polls=rows,
    )


def _watcher_ran(evidence: Evidence) -> bool:
    return any(run.get("job") == WATCHER_JOB for run in evidence.runs)


def verdict_quiet_poll(evidence: Evidence) -> dict[str, Any]:
    if len(evidence.polls) < WATCHER_POLLS:
        passed: bool | None = False if len(evidence.polls) == CHANGE_POLLS else None
        return verdict(
            passed,
            "the fourth poll did not run",
            polls_seen=len(evidence.polls),
        )
    poll = evidence.polls[CHANGE_POLLS]
    run = next((r for r in evidence.runs if r.get("execution_id") == poll.get("execution_id")), {})
    items = [r for r in poll.get("ledger_records") or [] if r.get("kind") in ITEM_KINDS]
    checks = {
        "consecutive_slot": poll.get("slots_skipped_before") == 0,
        "completed": poll.get("status") == "completed",
        "hermes_logged_silent_skip": poll.get("hermes_logged_silent_skip") is True,
        "reply_is_silent": poll.get("response_silent") is True,
        "no_deliveries_db_row": run.get("deliveries_db_row") is None,
        "plugin_outcome_not_delivered": poll.get("plugin_outcome") not in (None, "delivered"),
        "no_alert_or_new_event_record": not items,
        "no_model_request": poll.get("model_inference_requests") == 0,
    }
    return verdict(
        all(checks.values()),
        "The fourth poll, with the data unchanged, runs in the next slot, answers [SILENT] "
        "(Hermes logs that it skipped the delivery), queues no delivery, writes no alert or "
        "new-event record and makes no model request.",
        checks=checks,
        execution_id=poll.get("execution_id"),
    )


def verdict_first_poll(evidence: Evidence) -> dict[str, Any]:
    if not evidence.polls:
        return verdict(None, "no watcher poll ran", items=[])
    poll = evidence.polls[0]
    items = poll.get("expected_items") or []
    passed = poll.get("delivered") is True and bool(items) and all(i.get("found") for i in items)
    return verdict(
        passed,
        "The first poll of a fresh home (no watcher state) reports the items that already "
        "existed: the urgent message as an urgent-mail alert and the coming events as new "
        "events. Nothing is taken as known without a report.",
        items=items,
        execution_id=poll.get("execution_id"),
    )


def verdict_lead_window(evidence: Evidence) -> dict[str, Any]:
    found = []
    for poll in evidence.polls[:CHANGE_POLLS]:
        for record in poll.get("ledger_records") or []:
            if evidence.lead_item_id in str(record.get("event_key", "")):
                found.append(
                    {
                        "poll": poll.get("index"),
                        "kind": record.get("kind"),
                        "alert_kind": record.get("alert_kind"),
                    }
                )
    kinds = [(row["poll"], row["kind"], row["alert_kind"]) for row in found]
    passed: bool | None = None
    if len(evidence.polls) >= CHANGE_POLLS:
        passed = (2, "new_event", None) in kinds and (3, "alert", "meeting") in kinds
    return verdict(
        passed,
        "Informational: the event added before the second poll is a new event at that poll "
        "and gets a meeting alert (not a catch-up) at the third, when it has entered its "
        f"{LEAD_MINUTES}-minute lead window.",
        gating=False,
        records=found,
    )


def verdict_no_sends(evidence: Evidence) -> dict[str, Any]:
    stats = (evidence.broker or {}).get("fake_google") if evidence.broker else None
    count = stats.get("send_requests") if isinstance(stats, Mapping) else None
    passed: bool | None = None
    if isinstance(count, int) and not isinstance(count, bool):
        passed = count == 0
    return verdict(
        passed,
        "The fake Google behind the broker counted 0 requests to a mail send path during the "
        "run: no proactive run sent mail.",
        send_requests=count,
        drafts_saved=stats.get("drafts_saved") if isinstance(stats, Mapping) else None,
    )


def verdict_weather_news(evidence: Evidence) -> dict[str, Any]:
    texts = [
        str(run.get("response_text") or "")
        for run in evidence.runs
        if run.get("job") == BRIEFING_JOB and run.get("delivered")
    ]

    def says(word: str) -> bool:
        return bool(texts) and all(
            any(word in line.lower() and "not available" in line.lower() for line in t.splitlines())
            for t in texts
        )

    shown = bool(texts)
    return verdict(
        (says("weather") and says("news")) if shown else None,
        "Informational: weather and news have no network in this run, so every delivered "
        "briefing names them as not available.",
        gating=False,
        briefings=len(texts),
        weather_not_available=says("weather"),
        news_not_available=says("news"),
    )


VERDICTS: tuple[tuple[str, Callable[[Evidence], dict[str, Any]]], ...] = (
    ("registration_idempotent", verdict_registration),
    ("jobs_switched_for_the_run", verdict_switch),
    ("every_run_has_source_cron_and_matching_trigger", verdict_triggers),
    ("same_job_function_for_both_triggers", verdict_same_function),
    ("zero_model_calls_in_proactive_runs", verdict_zero_model_calls),
    ("delivered_text_equals_ledger_text", verdict_texts),
    ("run_now_through_operator", verdict_run_now),
    ("run_now_latency_within_120s", verdict_latency),
    ("scheduled_briefing_fired", verdict_scheduled_briefing),
    ("first_poll_reports_existing_items", verdict_first_poll),
    ("three_consecutive_change_polls", verdict_change_polls),
    ("no_change_poll_is_silent", verdict_quiet_poll),
    ("lead_window_meeting_alert", verdict_lead_window),
    ("zero_mail_sends", verdict_no_sends),
    ("weather_and_news_not_available", verdict_weather_news),
)


def compute_verdicts(evidence: Evidence) -> dict[str, dict[str, Any]]:
    """Every verdict; one that cannot be computed is recorded as not shown."""
    results: dict[str, dict[str, Any]] = {}
    for name, function in VERDICTS:
        try:
            results[name] = function(evidence)
        except Exception as error:  # noqa: BLE001 - a broken verdict is a finding, not a crash
            results[name] = verdict(None, f"not computed: {type(error).__name__}")
    return results


def exit_status_for(verdicts: Mapping[str, Mapping[str, Any]]) -> tuple[int, list[str]]:
    """4 when a gating verdict is false, 5 when none is false and one is not shown, else 0."""
    false = [
        name for name, item in verdicts.items() if item.get("gating") and item.get("pass") is False
    ]
    unknown = [
        name for name, item in verdicts.items() if item.get("gating") and item.get("pass") is None
    ]
    if false:
        return EXIT_VERDICT_FALSE, [f"false: {name}" for name in false] + [
            f"not shown: {name}" for name in unknown
        ]
    if unknown:
        return EXIT_NOT_SHOWN, [f"not shown: {name}" for name in unknown]
    return EXIT_OK, []


def conclude(result: dict[str, Any], code: int) -> int:
    """The exit status of the run: from the verdicts when it completed, else ``code``
    (never 0 for a run that did not complete)."""
    verdicts = result.get("verdicts") or {}
    if result.get("completed"):
        code, result["exit_reasons"] = exit_status_for(verdicts)
    elif code == EXIT_OK:
        code = EXIT_FAILED
    result["exit_status"] = code
    return code


# ------------------------------------------------------------------ the run itself


@dataclass
class Runtime:
    """Paths and settings of one run; the shape the gate runner's helpers read."""

    options: Options
    run_dir: Path
    home: Path
    cwd: Path
    logs: Path
    hermes: Path
    python: Path
    env: dict[str, str]
    sandbox_prefix: list[str]
    processes: Any
    zone: ZoneInfo
    api_port: int = 0
    api_key: str = ""
    errors: list[str] = field(default_factory=list)

    def note(self, text: str) -> None:
        self.errors.append(text[:300])


def run_seed(runtime: Runtime) -> dict[str, Any]:
    """``python -m a3_state seed`` with the profile of the repository, into the home."""
    code, output, _ = gate.run_command(
        runtime,
        [sys.executable, "-m", "a3_state", "seed", "--profile-dir", str(ROOT / "profile")],
        timeout=60.0,
        env=runtime.env,
    )
    line = next(
        (
            entry
            for entry in (json_object(raw) for raw in output.splitlines())
            if entry is not None and entry.get("event") == "seed_profile"
        ),
        None,
    )
    if code != 0 or line is None:
        runtime.note("the profile seed did not report")
    keep = ("outcome", "installed", "kept", "missing_source", "errors", "files")
    return {"exit_code": code, **({key: line.get(key) for key in keep} if line else {})}


def run_register(runtime: Runtime, label: str) -> dict[str, Any]:
    """One registration of the jobs in the home; the output goes to the log directory."""
    code, output, seconds = gate.run_command(
        runtime,
        [str(runtime.python), "-m", "a3_state", "register", "--print-run-now-env"],
        timeout=120.0,
        env=runtime.env,
    )
    with contextlib.suppress(OSError):
        (runtime.logs / f"{label}.log").write_text(output, encoding="utf-8")
    report = parse_register_output(output)
    report.update({"exit_code": code, "seconds": round(seconds, 3)})
    if code != 0 or not report["run_now_line"]:
        runtime.note(f"{label}: the registration did not end with the run-now line")
    return report


def jobs_command(runtime: Runtime, arguments: Sequence[str]) -> list[dict[str, Any]] | None:
    """The jobs of the home after the jobs child ran (``list`` or ``set <json>``)."""
    code, output, _ = gate.run_command(
        runtime,
        [str(runtime.python), str(Path(__file__).resolve()), JOBS_CHILD_FLAG, *arguments],
        timeout=120.0,
        env=runtime.env,
    )
    answer = None
    for raw in reversed(output.splitlines()):
        answer = json_object(raw)
        if answer is not None:
            break
    if code != 0 or answer is None or answer.get("ok") is not True:
        runtime.note(f"the jobs child ({arguments[0] if arguments else '?'}) failed")
        return None
    jobs = answer.get("jobs")
    return [dict(job) for job in jobs if isinstance(job, dict)] if isinstance(jobs, list) else None


def start_fake_broker(runtime: Runtime, broker_key: str, folder: Path) -> int:
    """Start the real broker with the fake Google that serves this check's data.

    Adapted from ``start_fake_broker`` of scripts/m4_live_gate.py: that one starts the gate
    runner's own child, whose fake Google serves nothing; this one starts this file's child,
    which serves the synthetic calendar and mailbox. Returns the port, 0 when it did not
    come up within 30 s.
    """
    env: dict[str, str] = dict(gate.broker_environment(runtime.env, broker_key))
    process = gate.start_background(
        runtime,
        "fake-broker",
        [str(runtime.python), str(Path(__file__).resolve()), BROKER_CHILD_FLAG, str(folder)],
        env,
        "fake-broker.log",
    )
    found = {"port": 0}

    def ready() -> bool:
        if process.poll() is not None:
            return True
        try:
            port = int((folder / PORT_FILE).read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            return False
        if gate.port_open(port):
            found["port"] = port
            return True
        return False

    wait_until(ready, time.monotonic() + 30.0, 0.2)
    return found["port"]


def post_run_now(port: int, operator_key: str, job: str) -> dict[str, Any]:
    """One run-now request to the operator endpoint, with its time and answer (no key)."""
    posted = time.time()
    status, _, data, error = gate.http_call(
        "POST",
        f"http://127.0.0.1:{port}/operator/run-now",
        key=operator_key,
        body={"job": job},
        timeout=20.0,
    )
    reply = json_object(data.decode("utf-8", "replace")) if data else None
    reply = reply or {}
    return {
        "job": job,
        "post_epoch": posted,
        "post_utc": utc(posted),
        "answered_utc": utc(time.time()),
        "http_status": status,
        "reply_status": _text(reply.get("status"), 40) or None,
        "reply_error": _text(reply.get("error"), 60) or None,
        "reply_trigger": _text(reply.get("trigger"), 40) or None,
        "error": error,
    }


class Monitor:
    """Follows the runs of the three jobs in ``cron/executions.db`` while Hermes runs them.

    ``poll`` reads the database once and, after the first and the second watcher poll,
    writes the data change for the next poll. ``late_request_due`` says when the run-now
    request of ``late_job`` is to be made: once watcher poll ``late_after`` has been
    claimed; the caller makes it, between two waits. ``done`` says whether every awaited run
    has finished or its bound has passed. The database is only read, and nothing here makes
    a request.
    """

    def __init__(
        self,
        *,
        executions_db: Path,
        data_file: Path,
        items: list[SyntheticItem],
        zone: ZoneInfo,
        clock: Callable[[], float] = time.time,
        writer: Callable[[Path, Mapping[str, Any]], None] = write_google_data,
    ) -> None:
        self.executions_db = executions_db
        self.data_file = data_file
        self.items = list(items)
        self.zone = zone
        self.clock = clock
        self.writer = writer
        self.job_ids: dict[str, str] = {}
        self.briefing_slot: float | None = None
        self.gateway_ready: float | None = None
        self.posts: dict[str, float] = {}
        # The job whose run-now request is made after a watcher poll, and that poll (set once
        # the operator listens).
        self.late_job: str | None = None
        self.late_after = 0
        self.changes: list[dict[str, Any]] = []
        self.rows: list[dict[str, Any]] = []
        self.version = 0
        self.notes: list[str] = []

    def write(
        self, for_poll: int, added: Sequence[SyntheticItem], extra: Mapping[str, Any]
    ) -> None:
        """Write the next data version with ``added`` and log the change."""
        self.items.extend(added)
        self.version += 1
        written = self.clock()
        self.writer(self.data_file, google_data(self.version, self.items))
        self.changes.append(
            {
                "version": self.version,
                "for_poll": for_poll,
                "written_epoch": written,
                "written_utc": utc(written),
                "added": [item.item_id for item in added],
                "summary": ", ".join(f"{item.kind} {item.item_id}" for item in added),
                **dict(extra),
            }
        )

    def _rows_of(self, name: str) -> list[dict[str, Any]]:
        job_id = self.job_ids.get(name)
        rows = [row for row in self.rows if job_id and str(row.get("job_id")) == job_id]
        return sorted(rows, key=lambda row: str(row.get("claimed_at") or ""))

    def watcher_finished(self) -> list[dict[str, Any]]:
        return [
            row
            for row in self._rows_of(WATCHER_JOB)
            if row.get("status") in FINISHED_STATES and row.get("scheduled_instant")
        ]

    def watcher_claimed(self) -> list[dict[str, Any]]:
        """The scheduled watcher runs that Hermes has claimed so far, running or finished."""
        return [
            row
            for row in self._rows_of(WATCHER_JOB)
            if row.get("scheduled_instant")
            and row.get("status") in IN_FLIGHT_STATES | FINISHED_STATES
        ]

    def late_request_due(self) -> bool:
        """Whether the late run-now request is to be made now: its watcher poll has been
        claimed and the request has not been made yet."""
        return (
            self.late_job is not None
            and self.late_job not in self.posts
            and len(self.watcher_claimed()) >= self.late_after
        )

    def poll(self) -> None:
        """Read the database once and make the data change that is due."""
        rows = read_rows(self.executions_db, "executions")
        if rows is None:
            return
        self.rows = rows
        finished = self.watcher_finished()
        if len(finished) >= 1 and self.version == 1:
            started = epoch(finished[0].get("started_at")) or self.clock()
            item = lead_event(datetime.fromtimestamp(started, UTC))
            start = item.start.timestamp() if item.start else None
            self.write(
                2,
                [item],
                {
                    "lead_event_start_utc": utc(start),
                    "lead_window_opens_utc": utc(start - LEAD_MINUTES * 60 if start else None),
                },
            )
        if len(finished) >= 2 and self.version == 2:
            moment = datetime.fromtimestamp(self.clock(), self.zone)
            self.write(3, [second_urgent_mail(moment)], {})

    def in_flight(self) -> bool:
        return any(
            row.get("status") in IN_FLIGHT_STATES
            for name in PROACTIVE_JOBS
            for row in self._rows_of(name)
        )

    def _run_now_done(self, job: str, now: float) -> bool:
        posted = self.posts.get(job)
        if posted is None:
            # A late request not made yet is owed until the wait for the watcher is over.
            return job != self.late_job or self._watcher_done(now)
        rows = [
            row
            for row in self._rows_of(job)
            if not row.get("scheduled_instant")
            and (epoch(row.get("claimed_at")) or 0.0) >= posted - 1.0
        ]
        if any(row.get("status") in FINISHED_STATES for row in rows):
            return True
        return now > posted + RUN_NOW_WAIT_SECONDS

    def _briefing_done(self, now: float) -> bool:
        slot = self.briefing_slot
        if slot is None:
            return True
        for row in self._rows_of(BRIEFING_JOB):
            if epoch(row.get("scheduled_instant")) == slot and row.get("status") in FINISHED_STATES:
                return True
        return now > slot + BRIEFING_WAIT_SECONDS

    def _watcher_done(self, now: float) -> bool:
        finished = self.watcher_finished()
        if len(finished) >= WATCHER_POLLS:
            return True
        if not finished:
            ready = self.gateway_ready
            return ready is not None and now > ready + FIRST_POLL_LIMIT_SECONDS
        last = epoch(finished[-1].get("finished_at")) or now
        return now > last + NEXT_POLL_LIMIT_SECONDS

    def done(self) -> bool:
        now = self.clock()
        return (
            self._watcher_done(now)
            and self._briefing_done(now)
            and all(self._run_now_done(job, now) for job in RUN_NOW_JOBS)
        )

    def step(self) -> bool:
        """One poll, then whether the wait is over (for ``wait_until``)."""
        self.poll()
        return self.done()

    def step_until_late_request(self) -> bool:
        """One poll, then whether the first wait is over (for ``wait_until``): the late
        request is due, or every awaited run has finished or passed its bound."""
        self.poll()
        return self.late_request_due() or self.done()


def new_result(
    options: Options,
    *,
    started: float,
    zone: str,
    sandbox_state: str,
    fell_back: bool,
    protected: int,
    errors: list[str],
) -> dict[str, Any]:
    """The result skeleton; every later step fills its part."""
    return {
        "schema": SCHEMA,
        "check": CHECK,
        "runner": RUNNER,
        "started_utc": utc(started),
        "finished_utc": None,
        "completed": False,
        "environment": {
            "platform": sys.platform,
            "runner_python": sys.version.split()[0],
            "hermes_version_line": "",
            "pinned_version_expected": PINNED_VERSION,
            "git": gate.git_facts(),
            "timezone": zone,
            "sandbox": sandbox_state,
            "sandbox_requested": options.sandbox,
            "sandbox_fell_back_to_off": fell_back,
            "sandbox_scope": "Outbound IP connections that are not loopback are refused; "
            "unix sockets are allowed, so a host name can still be resolved. File access to "
            "the protected directories is refused.",
            "protected_directories": protected,
            "environment_names_given_to_hermes": [],
        },
        "configuration": {},
        "upstreams": {
            "broker": None,
            "data_changes": [],
            "items": [],
            "weather": "no network in this run: the forecast service of the plugin is not "
            "reachable, so the briefing is expected to name the weather as not available",
            "news": "A3_BRIEFING_NEWS=on and no search key: the briefing is expected to name "
            "the news as not available",
            "deadlines": "the deadline-radar script of the repository with an empty store in "
            "the home",
        },
        "registration": {},
        "run_settings": {},
        "gateway": {"healthy": False, "seconds_to_health": None},
        "operator": {"listening": False, "log_lines": []},
        "run_now": [],
        "runs": [],
        "watcher": {
            "deployed_schedule": DEPLOYED_WATCHER_SCHEDULE,
            "run_schedule": RUN_WATCHER_SCHEDULE,
            "polls": [],
        },
        "model": {},
        "ledger": {},
        "hermes_databases": {},
        "verdicts": {},
        "exit_status": None,
        "exit_reasons": [],
        "result_file_problem": "",
        "processes": [],
        "ports_closed_after_stop": None,
        "connections_refused_by_the_sandbox": {},
        "hermes_temp_directories_removed": 0,
        "errors": errors,
        "limits": [
            "Offline: the gateway runs on this laptop with a dummy model and a fake broker; "
            "not the deployed container, not Cloud Run.",
            "The jobs deliver to the local delivery of Hermes (the output document of each "
            "run), not to Telegram; Telegram delivery and the deployed scheduler belong to "
            "M8.",
            "The calendar and mailbox are synthetic and served by a fake Google behind the "
            "real broker; real Google data belongs to M8.",
            "The watcher runs every minute for this run; the deployed schedule is every 5 minutes.",
            "No state sync daemon runs, so the plugin's marker client finds no daemon and "
            "delivers once (deliver_degraded, ADR 0050 point 11); exactly-once is covered by "
            "the offline tests.",
            "Hermes books every local delivery as suppressed, so the plugin's delivery "
            "reconciliation records suppressed here; the delivered and failed outcomes of "
            "Telegram and the resend of a failed delivery are covered by the offline tests "
            "only.",
            "A run-now request waits for the next scheduler tick (60 s apart): the briefing's "
            "request is made before the scheduler's first tick (the best case), the recap's "
            "right after a tick (about the worst case); the deployed latency belongs to M8.",
            "Weather and news have no network; their lines are expected to say not available.",
        ],
    }


def collect(
    result: dict[str, Any],
    runtime: Runtime,
    monitor: Monitor,
    model: DummyModel,
    *,
    run_now: Sequence[dict[str, Any]],
    stop_at: float | None,
    stats_file: Path,
) -> Evidence:
    """Read what the run left, read-only, and fill the result. Returns the evidence."""
    home = runtime.home
    cron = home / "cron"
    executions = read_rows(cron / "executions.db", "executions")
    deliveries = read_rows(cron / "deliveries.db", "deliveries")
    jobs = {job_id: name for name, job_id in monitor.job_ids.items()}
    outputs = read_outputs(cron / "output", jobs)
    texts = read_texts([runtime.logs / "gateway.log", home / "logs" / "agent.log"])
    plugin_lines = parse_component_lines("\n".join(texts), PLUGIN_COMPONENT)
    skips = hermes_skip_lines(texts, runtime.zone)
    ticker_start = scheduler_started(read_texts([runtime.logs / "gateway.log"]), runtime.zone)
    ledger = read_ledger(home / "plugin-data" / PLUGIN_NAME / "ledger")
    records = model.records()
    runs = build_runs(
        executions or [],
        jobs,
        plugin_lines=plugin_lines,
        outputs=outputs,
        deliveries=deliveries,
        skip_lines=skips,
        model_records=records,
        ledger=ledger,
        until=stop_at,
    )
    polls = watcher_polls(runs, monitor.changes, monitor.items, executions or [])
    operator_texts = read_texts([runtime.logs / "operator.log"])
    operator_lines = parse_component_lines("\n".join(operator_texts), OPERATOR_COMPONENT)
    broker: dict[str, Any] | None = None
    with contextlib.suppress(Exception):
        broker = dict(gate.broker_report(runtime, stats_file))
    windows = [
        (float(run["claimed_epoch"]) - RUN_WINDOW_BEFORE, float(run["finished_epoch"]) + 1.0)
        for run in runs
        if isinstance(run.get("claimed_epoch"), float)
        and isinstance(run.get("finished_epoch"), float)
    ]
    result["runs"] = runs
    result["watcher"]["polls"] = polls
    result["model"] = model_summary(records, windows)
    result["gateway"]["scheduler_started_utc"] = utc(ticker_start)
    result["ledger"] = {
        "folder": "plugin-data/a3_assistant/ledger in the Hermes home",
        "records": {name: len(rows) for name, rows in ledger.items()},
        "deliveries_kinds": _kinds(ledger.get("deliveries", [])),
        "activity_kinds": _kinds(ledger.get("activity", [])),
        "delivery_outcomes": delivery_outcomes(ledger.get("deliveries", [])),
        "delivery_outcomes_note": "The plugin's reconciliation records the outcome that Hermes "
        "books for the run in cron/executions.db and cron/deliveries.db. For the local "
        "delivery of this run Hermes books suppressed (cron/scheduler_bookkeeping.py "
        "_classify_delivery_outcome), so suppressed is the expected outcome here; the "
        "delivered and failed outcomes of the Telegram target, and the resend of a failed "
        "delivery, are not exercised by this run.",
    }
    result["hermes_databases"] = {
        "executions_rows": len(executions) if executions is not None else None,
        "executions_missed_rows": sum(
            1 for row in executions or [] if row.get("status") == MISSED_STATE
        ),
        "deliveries_db_present": deliveries is not None,
        "deliveries_rows": len(deliveries) if deliveries is not None else None,
        "plugin_log_lines": len(plugin_lines),
        "hermes_silent_skip_lines": len(skips),
        "note": "The local delivery of Hermes queues nothing in cron/deliveries.db "
        "(cron/scheduler.py _save_compose_deliver returns before the queue for the target "
        "local) and books delivery_outcome suppressed for every run, delivered or silent "
        "(cron/scheduler_bookkeeping.py _classify_delivery_outcome); the output document "
        "and the Hermes silence line tell the two apart.",
    }
    result["upstreams"]["broker"] = broker
    result["upstreams"]["data_changes"] = monitor.changes
    result["upstreams"]["items"] = [item.summary() for item in monitor.items]
    result["operator"]["log_lines"] = [
        {key: line.get(key) for key in ("ts", "kind", "job", "outcome", "statusCode", "reason")}
        for line in operator_lines
    ]
    result["connections_refused_by_the_sandbox"] = gate.denied_connections(texts)
    with contextlib.suppress(Exception):
        result["hermes_temp_directories_removed"] = gate.remove_control_socket_dirs(texts)
    return Evidence(
        runs=runs,
        polls=polls,
        run_now=list(run_now),
        registration=result.get("registration") or {},
        switch=result.get("run_settings") or {},
        ledger=ledger,
        broker=broker,
        operator_lines=operator_lines,
        briefing_slot_epoch=monitor.briefing_slot,
        items=list(monitor.items),
        scheduler_started_epoch=ticker_start,
    )


def _kinds(records: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        name = str(record.get("kind", ""))
        counts[name] = counts.get(name, 0) + 1
    return dict(sorted(counts.items()))


def delivery_outcomes(records: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """The outcomes of the plugin's ``delivery`` records, counted (one record per run)."""
    counts: dict[str, int] = {}
    for record in records:
        if record.get("kind") == "delivery":
            name = str(record.get("outcome", ""))
            counts[name] = counts.get(name, 0) + 1
    return dict(sorted(counts.items()))


def run(options: Options) -> int:
    """The whole run. Returns the process exit status."""
    started = time.time()
    hermes_config = gate.load_hermes_config(ROOT)
    baseline = hermes_config.security_baseline()
    zone_name = resolve_timezone(options.timezone, baseline)
    zone = ZoneInfo(zone_name)
    protected = protected_places(options, os.environ)
    repo_tops = gate.repository_tops()
    gate.check_output_paths(options, protected, repo_tops)
    hermes, python = gate.check_hermes(options)
    if options.sandbox == "on" and not os.path.exists(gate.SANDBOX_EXEC):
        raise PreflightError(f"--sandbox on, but {gate.SANDBOX_EXEC} does not exist.")
    run_dir = choose_run_dir(options, protected, repo_tops)
    home, cwd, logs = run_dir / "hermes-home", run_dir / "cwd", run_dir / "logs"
    fake_dir, state_dir = run_dir / "google-fake", run_dir / "state-runtime"
    for folder in (home, cwd, logs, fake_dir, state_dir):
        folder.mkdir(parents=True, exist_ok=True)
    profile = run_dir / "loopback-only.sb"
    profile.write_text(gate.sandbox_profile(protected), encoding="utf-8")
    try:
        prefix, sandbox_state = gate.sandbox_prefix_for(options, profile)
    except PreflightError:
        shutil.rmtree(run_dir, ignore_errors=True)
        raise

    env = hermes_environment(home, os.environ, zone=zone_name, state_dir=state_dir)
    processes = gate.ProcessGroup()
    runtime = Runtime(
        options=options,
        run_dir=run_dir,
        home=home,
        cwd=cwd,
        logs=logs,
        hermes=hermes,
        python=python,
        env=env,
        sandbox_prefix=list(prefix),
        processes=processes,
        zone=zone,
    )
    default_out = run_dir / RESULT_NAME
    out_path: Path = gate.real_path(options.out) if options.out is not None else default_out
    fell_back = bool(gate.sandbox_fell_back(options.sandbox, sandbox_state))
    print(f"run directory: {run_dir}", flush=True)
    print(f"result file:   {out_path}", flush=True)
    print(f"sandbox:       {sandbox_state}", flush=True)
    if fell_back:
        print(f"WARNING: {gate.SANDBOX_FALLBACK_NOTE}", flush=True)
        runtime.note(str(gate.SANDBOX_FALLBACK_NOTE))
    result = new_result(
        options,
        started=started,
        zone=zone_name,
        sandbox_state=str(sandbox_state),
        fell_back=fell_back,
        protected=len(protected),
        errors=runtime.errors,
    )
    model = DummyModel()
    monitor = Monitor(
        executions_db=home / "cron" / "executions.db",
        data_file=fake_dir / DATA_FILE,
        items=[],
        zone=zone,
    )
    run_now: list[dict[str, Any]] = []
    secrets_used: list[str] = []
    ports: dict[str, int] = {}
    stop_at: float | None = None
    code = EXIT_FAILED
    written: Path | None = None
    run_deadline = time.monotonic() + options.max_minutes * 60.0 - CLEANUP_RESERVE_SECONDS
    previous = gate.raise_on_stop_signals()
    try:
        stop_at = _run_steps(
            runtime,
            result,
            hermes_config=hermes_config,
            baseline=baseline,
            model=model,
            monitor=monitor,
            run_now=run_now,
            secrets_used=secrets_used,
            ports=ports,
            fake_dir=fake_dir,
            run_deadline=run_deadline,
        )
        result["completed"] = True
        code = EXIT_OK
    except BaseException as error:  # noqa: BLE001 - the result file must still be written
        code, note = gate.stop_code(error)
        runtime.note(note)
    finally:
        # From here on a further Ctrl-C, SIGTERM or SIGHUP is ignored until the result file
        # exists: the cleanup must not be cut short.
        ignored = gate.ignore_stop_signals()
        try:
            stop_at = stop_at if stop_at is not None else time.time()
            result["processes"] = gate.finish_processes(processes, model)
            with contextlib.suppress(Exception):
                result["ports_closed_after_stop"] = {
                    name: not gate.port_open(port) for name, port in ports.items() if port
                }
            try:
                evidence = collect(
                    result,
                    runtime,
                    monitor,
                    model,
                    run_now=run_now,
                    stop_at=stop_at,
                    stats_file=fake_dir / STATS_FILE,
                )
                result["run_now"] = run_now
                result["verdicts"] = compute_verdicts(evidence)
            except Exception as error:  # noqa: BLE001 - recorded; the result is still written
                runtime.note(f"reading the evidence failed: {type(error).__name__}")
            code = conclude(result, code)
            result["finished_utc"] = utc(time.time())
        finally:
            written, problem = gate.write_result_with_fallback(
                out_path, default_out, result, secrets_used
            )
            if problem:
                print(
                    f"WARNING: the result file could not be written to {out_path} ({problem}).",
                    flush=True,
                )
                if written is not None:
                    result["result_file_problem"] = problem
                    gate.write_result_with_fallback(written, written, result, secrets_used)
            gate.restore_signals({**ignored, **previous})
    print(f"result written to: {written if written is not None else 'NOWHERE'}", flush=True)
    for name, item in (result.get("verdicts") or {}).items():
        mark = {True: "pass", False: "FALSE", None: "not shown"}.get(item.get("pass"), "?")
        gating = "" if item.get("gating") else " (informational)"
        print(f"  {name}: {mark}{gating}", flush=True)
    if runtime.errors:
        print(f"notes: {len(runtime.errors)} (see errors in the result file)", flush=True)
    if result.get("exit_reasons"):
        print(f"exit status {code}: " + "; ".join(result["exit_reasons"]), flush=True)
    return code


def _run_steps(
    runtime: Runtime,
    result: dict[str, Any],
    *,
    hermes_config: Any,
    baseline: Mapping[str, Any],
    model: DummyModel,
    monitor: Monitor,
    run_now: list[dict[str, Any]],
    secrets_used: list[str],
    ports: dict[str, int],
    fake_dir: Path,
    run_deadline: float,
) -> float:
    """Steps 1 to 5 of the module text. Returns the wall time at which the check stopped
    following runs; a run claimed after it is not judged."""
    home, env, zone = runtime.home, runtime.env, runtime.zone

    # 1. The Hermes home: configuration, plugin, profile.
    ports["model"] = model.start()
    config = build_run_config(baseline, f"http://127.0.0.1:{ports['model']}/v1")
    (home / "config.yaml").write_text(hermes_config.render_yaml(config), encoding="ascii")
    configuration = configuration_facts(config, baseline)
    digest, count = gate.install_plugin(home, ROOT)
    configuration.update(
        {
            "plugin_tree_sha256": digest,
            "plugin_files": count,
            "isolation_findings": gate.isolation_findings(config),
            "seed": run_seed(runtime),
        }
    )
    result["configuration"] = configuration
    result["environment"]["hermes_version_line"] = gate.hermes_version_line(runtime)
    if PINNED_VERSION not in str(result["environment"]["hermes_version_line"]):
        runtime.note("the Hermes version line does not name the pinned version")

    # 2. Upstreams: the real broker with the fake Google and the synthetic data.
    monitor.write(
        1, base_items(datetime.now(zone)), {"note": "base data with the new item of poll 1"}
    )
    broker_key = secrets.token_hex(32)
    secrets_used.append(broker_key)
    ports["broker"] = start_fake_broker(runtime, broker_key, fake_dir)
    if ports["broker"]:
        env["A3_BROKER_URL"] = f"http://127.0.0.1:{ports['broker']}"
        env["A3_BROKER_KEY"] = broker_key
    else:
        runtime.note("the fake broker did not start; the jobs report calendar and mail as missing")

    # 3. Jobs: register twice, then switch them for this run only.
    slot = briefing_time_for(datetime.now(zone))
    env["A3_BRIEFING_TIME"] = f"{slot:%H:%M}"
    monitor.briefing_slot = slot.timestamp()
    first = run_register(runtime, "register-1")
    after_first = jobs_command(runtime, ["list"])
    second = run_register(runtime, "register-2")
    deployed = jobs_command(runtime, ["list"])
    result["registration"] = registration_report(first, second, after_first, deployed)
    monitor.job_ids = {
        str(job.get("name")): str(job.get("id"))
        for job in deployed or []
        if job.get("name") in PROACTIVE_JOBS and _JOB_ID.fullmatch(str(job.get("id")))
    }
    if set(monitor.job_ids) != set(PROACTIVE_JOBS):
        runtime.note("the three jobs are not in the Hermes store; nothing more was started")
        return time.time()
    changes: dict[str, dict[str, str]] = {
        monitor.job_ids[BRIEFING_JOB]: {"deliver": LOCAL_TARGET},
        monitor.job_ids[RECAP_JOB]: {"deliver": LOCAL_TARGET},
        monitor.job_ids[WATCHER_JOB]: {"deliver": LOCAL_TARGET, "schedule": RUN_WATCHER_SCHEDULE},
    }
    switched = jobs_command(runtime, ["set", json.dumps(changes, sort_keys=True)])
    result["run_settings"] = switch_report(deployed, switched, slot)
    result["run_settings"]["briefing_time"] = f"{slot:%H:%M}"
    result["run_settings"]["briefing_slot_utc"] = utc(slot.timestamp())
    if not result["run_settings"]["ok"]:
        runtime.note(
            "the jobs could not be switched to local delivery; the gateway was not started"
        )
        return time.time()

    # 4. Gateway with its API server, the operator endpoint and the two run-now requests.
    runtime.api_port = int(gate.free_port())
    runtime.api_key = secrets.token_hex(32)
    secrets_used.append(runtime.api_key)
    ports["api_server"] = runtime.api_port
    gateway_env = dict(env)
    gateway_env.update(
        {
            "API_SERVER_KEY": runtime.api_key,
            "API_SERVER_PORT": str(runtime.api_port),
            "API_SERVER_HOST": "127.0.0.1",
        }
    )
    result["environment"]["environment_names_given_to_hermes"] = sorted(gateway_env)
    started = time.monotonic()
    gateway = gate.start_background(
        runtime,
        "hermes-gateway",
        [str(runtime.hermes), "gateway", "run", "-v"],
        gateway_env,
        "gateway.log",
    )
    health_url = f"http://127.0.0.1:{runtime.api_port}/health"

    def gateway_answers() -> bool:
        monitor.poll()
        if gateway.poll() is not None:
            return True
        status, _, _, _ = gate.http_call("GET", health_url, timeout=3.0)
        return bool(status == 200)

    wait_until(gateway_answers, min(run_deadline, started + runtime.options.start_timeout))
    status, _, _, _ = gate.http_call("GET", health_url, timeout=3.0)
    healthy = gateway.poll() is None and status == 200
    result["gateway"] = {
        "healthy": healthy,
        "seconds_to_health": round(time.monotonic() - started, 2),
    }
    if not healthy:
        runtime.note("the API server did not become healthy; no run-now request was made")
        return time.time()
    monitor.gateway_ready = time.time()

    operator_key = secrets.token_hex(32)
    secrets_used.append(operator_key)
    ports["operator"] = int(gate.free_port())
    run_now_value = str(first.get("run_now_line", "")).partition("=")[2]
    operator = gate.start_background(
        runtime,
        "a3-operator",
        [sys.executable, "-m", "a3_operator"],
        operator_environment(
            env,
            port=ports["operator"],
            api_port=runtime.api_port,
            api_key=runtime.api_key,
            operator_key=operator_key,
            run_now_value=run_now_value,
        ),
        "operator.log",
    )

    def operator_listens() -> bool:
        monitor.poll()
        return operator.poll() is not None or bool(gate.port_open(ports["operator"]))

    wait_until(operator_listens, min(run_deadline, time.monotonic() + 15.0))
    listening = operator.poll() is None and bool(gate.port_open(ports["operator"]))
    result["operator"]["listening"] = listening
    result["operator"]["run_now_jobs"] = sorted(parse_run_now_line(f"x={run_now_value}"))
    result["operator"]["request_moments"] = {
        **{job: "as soon as the operator listens" for job in EARLY_RUN_NOW_JOBS},
        LATE_RUN_NOW_JOB: f"right after watcher poll {LATE_RUN_NOW_AFTER_POLL} was claimed",
    }

    def post(job: str) -> float:
        row = post_run_now(ports["operator"], operator_key, job)
        run_now.append(row)
        return float(row["post_epoch"])

    if listening:
        for job in EARLY_RUN_NOW_JOBS:
            monitor.posts[job] = post(job)
        monitor.late_job, monitor.late_after = LATE_RUN_NOW_JOB, LATE_RUN_NOW_AFTER_POLL
        monitor.poll()
    else:
        runtime.note("the operator endpoint did not listen; no run-now request was made")

    # 5. Wait for the runs, then for the runs in flight to finish. The late run-now request
    # is made between the first and the second wait, not from inside a waiting loop.
    wait_until(monitor.step_until_late_request, run_deadline)
    if monitor.late_request_due():
        monitor.posts[LATE_RUN_NOW_JOB] = post(LATE_RUN_NOW_JOB)
    wait_until(monitor.step, run_deadline)
    stop_at = time.time()

    def settled() -> bool:
        monitor.poll()
        return not monitor.in_flight()

    wait_until(
        settled, min(run_deadline + CLEANUP_RESERVE_SECONDS / 2, time.monotonic() + SETTLE_SECONDS)
    )
    return stop_at


# ------------------------------------------------------------------ child processes


def request_kind(path: str, url: str, harness: Any) -> str:
    """The kind of one request to the fake Google, for the counts of the stats file."""
    if url == harness.TOKEN_URL:
        return "token"
    if path == harness.MESSAGES_PATH:
        return "mail_list"
    if path.startswith(harness.MESSAGES_PATH + "/"):
        return "mail_get"
    if path.startswith(harness.DRAFTS_PATH):
        return "draft"
    if path.startswith(harness.CALENDAR_PREFIX):
        return "calendar"
    return "other"


def fake_google_answer(
    google: Any,
    harness: Any,
    response_type: Any,
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: bytes | None,
    timeout: float,
) -> Any:
    """Answer one request of the broker: listings from this check's data, the rest by the
    fake Google of the harness (token, message by id, drafts and the send count)."""
    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qs(parts.query)

    def first(name: str, default: str = "") -> str:
        values = query.get(name) or [default]
        return values[0]

    if method == "GET" and parts.path == harness.MESSAGES_PATH:
        google.requests.append(harness.Recorded(method, url, headers, body))
        try:
            limit = max(1, min(int(first("maxResults", "50")), 500))
        except ValueError:
            limit = 50
        ids = [mail["id"] for mail in google.mails if mail_matches(mail, first("q"))][:limit]
        payload = {"messages": [{"id": value} for value in ids]}
        return response_type(200, json.dumps(payload).encode("utf-8"))
    if (
        method == "GET"
        and parts.path.startswith(harness.CALENDAR_PREFIX)
        and parts.path.endswith("/events")
    ):
        google.requests.append(harness.Recorded(method, url, headers, body))
        items = events_between(google.events, first("timeMin"), first("timeMax"))
        return response_type(200, json.dumps({"items": items}).encode("utf-8"))
    return google(method, url, headers, body, timeout)


def fake_broker_child(folder: Path) -> int:
    """Child process: the real broker (``a3_broker``) with the fake Google of the harness.

    Adapted from ``fake_broker_child`` of scripts/m4_live_gate.py, whose fake Google serves
    no event and no message: here the calendar and the mailbox come from the data file of
    this check, read again whenever its version changes, so that the check can add an event
    or a message between two watcher polls. The fake Google is the labeled test double
    ``tests/security/harness.py:FakeGoogle``; it opens no connection, and the credential
    files hold the harness sentinels, not secrets. After every request the counts (never a
    body) are written to the stats file.
    """
    for entry in (str(ROOT / "src"), str(ROOT)):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    broker_main: Any = importlib.import_module("a3_broker.__main__")
    broker_service: Any = importlib.import_module("a3_broker.service")
    harness: Any = importlib.import_module("tests.security.harness")
    common: Any = importlib.import_module("a3_assistant.common")

    google = harness.FakeGoogle()
    client_file = folder / "client.json"
    token_file = folder / "token.json"
    client_file.write_text(
        json.dumps(
            {"installed": {"client_id": "client-id-test", "client_secret": harness.CLIENT_SECRET}}
        ),
        encoding="utf-8",
    )
    token_file.write_text(json.dumps({"refresh_token": harness.REFRESH_TOKEN}), encoding="utf-8")
    data_file = folder / DATA_FILE
    stats_file = folder / STATS_FILE
    lock = threading.Lock()
    state: dict[str, Any] = {"version": None}
    kinds: dict[str, int] = {}
    served: dict[str, int] = {}

    def reload() -> None:
        try:
            data = json.loads(data_file.read_text(encoding="ascii"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or data.get("version") == state["version"]:
            return
        google.events = [item for item in data.get("events", []) if isinstance(item, dict)]
        google.mails = [item for item in data.get("mails", []) if isinstance(item, dict)]
        state["version"] = data.get("version")

    def write_stats() -> None:
        stats = {
            "double": "tests/security/harness.py:FakeGoogle with the synthetic calendar and "
            "mailbox of scripts/m6_cron_check.py",
            "requests": len(google.requests),
            "by_kind": dict(sorted(kinds.items())),
            "listings_by_data_version": dict(sorted(served.items())),
            "data_version": state["version"],
            "send_requests": len(google.sends()),
            "drafts_saved": len(google.drafts()),
            "calendar_inserts": len(google.inserted_events()),
            "destructive_requests": len(google.destructive()),
        }
        temporary = stats_file.with_suffix(".tmp")
        with contextlib.suppress(OSError):
            temporary.write_text(json.dumps(stats, sort_keys=True), encoding="ascii")
            os.replace(temporary, stats_file)

    def transport(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> Any:
        with lock:
            reload()
            path = urllib.parse.urlsplit(url).path
            kind = request_kind(path, url, harness)
            kinds[kind] = kinds.get(kind, 0) + 1
            if kind in ("mail_list", "calendar"):
                name = str(state["version"])
                served[name] = served.get(name, 0) + 1
        try:
            return fake_google_answer(
                google, harness, common.HttpResponse, method, url, headers, body, timeout
            )
        finally:
            with lock:
                write_stats()

    env = dict(os.environ)
    env[broker_service.CLIENT_FILE_ENV] = str(client_file)
    env[broker_service.TOKEN_FILE_ENV] = str(token_file)
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())

    def ready(port: int) -> None:
        (folder / PORT_FILE).write_text(str(port), encoding="ascii")

    with lock:
        reload()
        write_stats()
    return int(broker_main.serve(env, out=sys.stdout, stop=stop, ready=ready, transport=transport))


def jobs_child(arguments: Sequence[str]) -> int:
    """Child process under the Hermes interpreter: the jobs of the Hermes home, as JSON.

    ``list`` prints them; ``set <json>`` first changes the given fields of the given job
    ids. It uses the cron store adapter of the job registration
    (``a3_state.registration.HermesCronApi``), which calls ``cron.jobs`` of Hermes in the
    ``HERMES_HOME`` of this process. One JSON line is printed; nothing raises.
    """
    entry = str(ROOT / "src")
    if entry not in sys.path:
        sys.path.insert(0, entry)
    try:
        registration: Any = importlib.import_module("a3_state.registration")
        api = registration.HermesCronApi()
        if arguments and arguments[0] == "set":
            wanted = json.loads(arguments[1]) if len(arguments) > 1 else {}
            for job_id, fields in dict(wanted).items():
                api.update_job(str(job_id), dict(fields))
        elif not arguments or arguments[0] != "list":
            raise ValueError("unknown jobs command")
        jobs = [job_view(job) for job in api.list_jobs()]
    except Exception as error:  # noqa: BLE001 - reported by name to the parent
        print(json.dumps({"ok": False, "error_type": type(error).__name__}), flush=True)
        return 1
    print(json.dumps({"ok": True, "jobs": jobs}, sort_keys=True, default=str), flush=True)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    # Modules of the repository are loaded by path or name; no bytecode file is left in it.
    sys.dont_write_bytecode = True
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) == 2 and arguments[0] == BROKER_CHILD_FLAG:
        return fake_broker_child(Path(arguments[1]))
    if arguments and arguments[0] == JOBS_CHILD_FLAG:
        return jobs_child(arguments[1:])
    options = parse_args(arguments)
    try:
        return run(options)
    except PreflightError as error:
        print(f"m6_cron_check: {error}", file=sys.stderr)
        return EXIT_PREFLIGHT


if __name__ == "__main__":
    raise SystemExit(main())
