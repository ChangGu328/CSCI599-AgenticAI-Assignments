#!/usr/bin/env python3
"""Window-end tooling of M9: record the end of the 48-hour window, export the window's
evidence read-only, and reconcile the export against planning/TEST_PLAN.md Section 13
(T-MEM-10, T-MEM-12, T-MEM-14, T-ROUTE-21, T-SKILL-05, T-DOC-07).

``end [--dry-run]``
    Reads the UTC clock with ``date -u '+%Y-%m-%dT%H:%M:%SZ'`` (the Python clock is the
    cross-check, and the fallback when ``date`` cannot run). Refuses, and writes nothing,
    while the reading is earlier than the recorded start plus 48 hours, and when an end
    record exists already: the end is recorded once, at the moment, and never recreated.
    The start is ``window.start_utc`` of
    ``planning/evidence/m7-freeze-and-window-start-20261115.json``. Otherwise it writes
    ``planning/evidence/m9-window-end-<stamp>.json`` at once and prints it. The end is a
    minimum: the window ran at least that long. ``--dry-run`` writes nothing.

``export --since UTC --until UTC [--out DIR] [--evidence-dir DIR]``
    Refuses an empty or unset ``A3_STATE_BUCKET`` before any path is built. Pulls, read
    only, the window's records into ``.artifacts/m9/export-<stamp>/`` (git-ignored), one
    JSONL file per kind, and writes a summary (counts, time spans and the SHA-256 of each
    file) as ``export.json`` there and as ``m9-window-export-<stamp>.json`` in the evidence
    directory (default ``planning/evidence``; a dry run passes a directory under
    ``.artifacts``). Sources: Cloud Logging lines of the instance (supervisor lifecycle and
    heartbeat, dependency states, job runs, routing, state changes, web requests, markers,
    snapshot lines, platform system lines, non-2xx request lines, Cloud Run audit lines),
    the instance conditions, and the state bucket (heartbeat object names, the snapshot
    listing, the newest manifest and its ledger day files, the marker names). Cloud
    Logging is read in fixed time slices and paged by time inside a slice. Every record
    keeps a fixed set of fields and passes the sanitizer: the project id, the project
    number (the bucket suffix), every URL host, mail addresses, a few host shapes, IPv4
    addresses and numeric ids of 6 or more digits become placeholders; message text,
    principals, request hosts and queries are never kept. All output is built and checked
    (ASCII, the secret shapes of ``scripts/workflow.py``, no identifier left) before the
    first file is written.

``reconcile --export DIR [--planned-limit 177] [--normal-limit 180] [--evidence-dir DIR]``
    Checks the files of an export against its summary, then writes
    ``m9-window-reconciliation-<stamp>.json`` with a verdict per rule: window length;
    heartbeat gaps from the log lines and from the bucket objects (a gap that holds a
    ``planned_restart`` line, or a boot change after a boot that logged one, is a planned
    slot); one image digest and build id in every heartbeat and only platform audit lines;
    the jobs against the definitions in ``src/a3_state/registration.py`` (expected and
    actual briefings and recaps, one delivery record per delivered run, the watcher on its
    five-minute grid with the catch-up rule after a restart); the incidents; local
    reachability (T-ROUTE-21); skill use (T-SKILL-05); normal use per window day; and the
    export timing and contents (T-MEM-12).

Safety: every cloud command is one of a fixed read-only set (``logging read``,
``storage ls``, ``storage cat`` of a snapshot manifest or a ledger blob named by it,
``config get-value``, ``beta run instances describe`` with a conditions-only format),
always with ``--quiet``; any other command is refused before it runs. Nothing is written
to the cloud, no chat turn is made, no secret is read, and gcloud's own messages are
masked before they are printed. This tool waits for nothing.

Exit status: 0 done and every verdict passed; 1 failed midway; 2 usage; 3 refused before
anything was written; 4 done and a verdict is false; 5 done, no verdict false, and one is
open or could not be shown (for ``export``: a source could not be read).

Standard library only. Runs under the system ``python3`` (3.13 or newer). See
``deploy/m9-window-end.md``.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]


def _load_workflow() -> Any:
    """``scripts/workflow.py`` as a module, for its ASCII and secret-shape check
    (``safe_text``), so that every file this tool writes passes the check that
    ``workflow.py check`` applies to the repository. Loaded by its fixed name from this
    directory (appended to the import path, so that no module of the caller is shadowed),
    without writing bytecode."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.append(here)
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        return importlib.import_module("workflow")
    finally:
        sys.dont_write_bytecode = saved


def _load_registration() -> Any:
    """``src/a3_state/registration.py``, the definitions of the proactive jobs."""
    source = str(ROOT / "src")
    if source not in sys.path:
        sys.path.append(source)
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        return importlib.import_module("a3_state.registration")
    finally:
        sys.dont_write_bytecode = saved


workflow: Any = _load_workflow()

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_REFUSED = 3
EXIT_FALSE = 4
EXIT_OPEN = 5

PASS = "pass"
FAIL = "fail"
OPEN = "open"
NOT_SHOWN = "not_shown"

START_RECORD = "planning/evidence/m7-freeze-and-window-start-20261115.json"
WINDOW = timedelta(hours=48)
EXPORT_DEADLINE = timedelta(minutes=60)
EVIDENCE_DIR = "planning/evidence"
ARTIFACTS = ".artifacts"
EXPORT_PARENT = ".artifacts/m9"
END_PREFIX = "m9-window-end-"
EXPORT_PREFIX = "m9-window-export-"
RECONCILE_PREFIX = "m9-window-reconciliation-"
EXPORT_SUMMARY = "export.json"
TOOL = "scripts/m9_window.py"

INSTANCE = "csci599-a3"
REGION = "us-west2"
BUCKET_ENV = "A3_STATE_BUCKET"
BUCKET_NAME = re.compile(r"csci599-a3-state-([0-9]{6,20})")
PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
STATE_PREFIX = "state"
HEARTBEAT_PREFIX = "evidence/heartbeat"
LOG_BASE = f'resource.type="cloud_run_instance" AND resource.labels.instance_name="{INSTANCE}"'
# The two large groups (about 1,100 and 2,800 lines in 12 hours on the instance) are read
# in 12-hour slices, the three small ones in one; a slice that reaches PAGE_LIMIT pages on
# by time. Few calls keep the export under the read quota of Cloud Logging.
SLICE = timedelta(hours=12)
PAGE_LIMIT = 5000
MAX_PAGES_PER_SLICE = 40
COMMAND_TIMEOUT_SECONDS = 600.0
LEDGER_ATTEMPTS = 3

HEARTBEAT = "heartbeat"
LIFECYCLE_KINDS: tuple[str, ...] = (
    "startup",
    "restore",
    "boot_complete",
    "gateway_start_aligned",
    "planned_restart",
    "shutdown_begin",
    "shutdown_complete",
    "restart_switch",
    "tailscale_recovery",
    "child_started",
    "child_stopped",
    "jobs_registered",
    "secrets_changed",
    "heartbeat_object_failed",
    "supervisor_crashed",
    "boot_error",
)
DEPENDENCY_KIND = "dependency_state"
JOB_KIND = "job_run"
ROUTING_KINDS: tuple[str, ...] = ("route_decision", "route_result", "model_call")
STATE_CHANGE_KIND = "state_change"
WEB_KIND = "web_request"
MARKER_KIND = "marker"
APP_KINDS: tuple[str, ...] = (
    HEARTBEAT,
    *LIFECYCLE_KINDS,
    DEPENDENCY_KIND,
    JOB_KIND,
    *ROUTING_KINDS,
    STATE_CHANGE_KIND,
    WEB_KIND,
    MARKER_KIND,
)
SYNC_KINDS: tuple[str, ...] = ("sync", "snapshot", "shutdown")
SYNC_EVENTS: tuple[str, ...] = ("snapshot", "final_snapshot")

# One JSONL file per kind; every file is written, an empty one included.
F_HEARTBEAT = "logs-heartbeat"
F_LIFECYCLE = "logs-lifecycle"
F_DEPENDENCY = "logs-dependency-state"
F_JOB = "logs-job-run"
F_ROUTING = "logs-routing"
F_STATE_CHANGE = "logs-state-change"
F_WEB = "logs-web-request"
F_MARKER = "logs-marker"
F_SYNC = "logs-sync"
F_PLATFORM = "logs-platform"
F_REQUESTS = "logs-requests"
F_AUDIT = "logs-audit"
F_CONDITIONS = "instance-conditions"
F_BUCKET_HEARTBEAT = "bucket-heartbeat"
F_BUCKET_SNAPSHOTS = "bucket-snapshots"
F_BUCKET_MARKERS = "bucket-markers"
F_ACTIVITY = "ledger-activity"
F_DELIVERIES = "ledger-deliveries"
FILES: tuple[str, ...] = (
    F_HEARTBEAT,
    F_LIFECYCLE,
    F_DEPENDENCY,
    F_JOB,
    F_ROUTING,
    F_STATE_CHANGE,
    F_WEB,
    F_MARKER,
    F_SYNC,
    F_PLATFORM,
    F_REQUESTS,
    F_AUDIT,
    F_CONDITIONS,
    F_BUCKET_HEARTBEAT,
    F_BUCKET_SNAPSHOTS,
    F_BUCKET_MARKERS,
    F_ACTIVITY,
    F_DELIVERIES,
)
FILE_OF_KIND: Mapping[str, str] = {
    HEARTBEAT: F_HEARTBEAT,
    **{kind: F_LIFECYCLE for kind in LIFECYCLE_KINDS},
    DEPENDENCY_KIND: F_DEPENDENCY,
    JOB_KIND: F_JOB,
    **{kind: F_ROUTING for kind in ROUTING_KINDS},
    STATE_CHANGE_KIND: F_STATE_CHANGE,
    WEB_KIND: F_WEB,
    MARKER_KIND: F_MARKER,
}
# The payload fields kept per kind; every other field is dropped.
FIELDS: Mapping[str, tuple[str, ...]] = {
    "startup": ("buildId", "imageDigest", "configProblems"),
    "restore": (
        "outcome",
        "reason",
        "snapshot_id",
        "files_restored",
        "duration_ms",
        "degraded",
        "attempt",
        "error_type",
    ),
    "boot_complete": ("seconds",),
    "gateway_start_aligned": ("waitSeconds",),
    "planned_restart": ("slotUtc", "uptimeSeconds", "switch"),
    "shutdown_begin": ("reason", "signal"),
    "shutdown_complete": ("reason", "seconds", "exitStatus"),
    "restart_switch": ("state", "previous", "switch"),
    "tailscale_recovery": ("action", "reason"),
    "child_started": ("child",),
    "child_stopped": ("child", "exitStatus"),
    "jobs_registered": ("count", "jobs"),
    "secrets_changed": ("roles",),
    "heartbeat_object_failed": ("outcome",),
    "supervisor_crashed": ("error",),
    "boot_error": ("error",),
    DEPENDENCY_KIND: ("dependency", "status", "previous"),
    JOB_KIND: (
        "job",
        "trigger",
        "outcome",
        "catchUp",
        "markerDecision",
        "items",
        "executionId",
        "takenSlot",
        "operatorPath",
        "source",
        "error",
        "latencyMs",
    ),
    "route_decision": (
        "requestId",
        "source",
        "target",
        "reason",
        "model",
        "localAvailable",
        "cloudCooldown",
        "privacy",
        "simple",
        "toolTask",
        "reasoningHeavy",
        "helperTask",
        "latencyMs",
    ),
    "route_result": (
        "requestId",
        "source",
        "target",
        "servedModel",
        "reason",
        "succeeded",
        "turnFinal",
        "failover",
        "errorKind",
        "latencyMs",
    ),
    "model_call": (
        "requestId",
        "source",
        "target",
        "servedModel",
        "reason",
        "succeeded",
        "statusCode",
        "attempt",
        "errorKind",
        "latencyMs",
    ),
    STATE_CHANGE_KIND: ("event", "available", "active", "on", "cause", "seconds"),
    WEB_KIND: ("method", "path", "status", "latencyMs"),
    MARKER_KIND: ("event", "ok", "op", "job", "slot", "status", "reason", "error", "error_type"),
    "sync": (
        "event",
        "outcome",
        "ok",
        "snapshot_id",
        "previous_snapshot_id",
        "files",
        "uploaded_blobs",
        "reused_blobs",
        "carried_forward",
        "reason",
        "error",
        "error_type",
        "waited_ms",
        "duration_ms",
    ),
}
ACTIVITY_FIELDS: tuple[str, ...] = (
    "v",
    "ts",
    "kind",
    "id",
    "channel",
    "label",
    "tools",
    "route",
    "outcome",
    "job",
    "trigger",
    "execution_id",
    "operator_path",
    "items",
    "source",
    "what",
    "count",
)
DELIVERY_FIELDS: tuple[str, ...] = (
    "v",
    "ts",
    "kind",
    "id",
    "job",
    "trigger",
    "execution_id",
    "channel",
    "trigger_time",
    "marker",
    "catch_up",
    "retry_of",
    "supersedes",
    "alert_kind",
    "shown",
    "refs",
    "outcome",
    "delivery_time",
    "error",
)
HANDED_KINDS: tuple[str, ...] = ("briefing", "recap", "alert", "new_event")
LEDGER_PATH = re.compile(
    r"plugin-data/a3_assistant/ledger/(activity|deliveries)-\d{4}-\d{2}-\d{2}\.jsonl"
)
SNAPSHOT_ID = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{6}")
MANIFEST_OBJECT = re.compile(
    rf"{STATE_PREFIX}/snapshots/\d{{8}}T\d{{6}}Z-[0-9a-f]{{6}}/manifest\.json"
)
BLOB_OBJECT = re.compile(rf"{STATE_PREFIX}/blobs/([0-9a-f]{{64}})")
HEARTBEAT_OBJECT = re.compile(
    rf"{HEARTBEAT_PREFIX}/(\d{{8}})/(\d{{8}}T\d{{6}}Z)-([0-9a-f]{{12}})\.json"
)
MARKER_OBJECT = re.compile(
    rf"{STATE_PREFIX}/markers/([a-z0-9-]{{1,40}})/([A-Za-z0-9_.:-]{{1,120}})"
)
HEALTH_PATH = "/health"
MAINTENANCE_PAUSE = "pausing due to scheduled maintenance"
MAINTENANCE_RESUME = "resuming after scheduled maintenance"

# The skills of T-SKILL-05 by the tools the activity ledger names (activity.TOOL_CATEGORIES).
CUSTOM_SKILL = "deadline_radar"
SKILL_TOOLS: Mapping[str, tuple[str, ...]] = {
    "calendar": ("calendar_",),
    "email": ("email_",),
    "web_search": ("search_web", "web_search", "web_extract"),
    "weather": ("weather_",),
    CUSTOM_SKILL: ("deadline_",),
}
CHANNELS: tuple[str, ...] = ("telegram", "web_ui")
TURNS_PER_DAY = 6
TURNS_PER_CHANNEL = 3
LOCAL_DEPENDENCY = "local_model"
LOCAL_OK: frozenset[str] = frozenset({"ok", "starting"})
LOCAL_RECORD_EVERY = timedelta(minutes=5)
PENDING_DELIVERY = timedelta(minutes=30)
# The one delivery outcome that is not final (a3_assistant/ledger.py FINAL_OUTCOMES).
QUEUED = "queued"
CHANGE_LINE_WINDOW = timedelta(seconds=120)
PAUSE_SLACK = timedelta(seconds=120)
# A job cannot start before its slot; a start computed from the log time minus the run's
# latency may still read a little early. Runs start 6 to 88 s into their slot on the
# deployed instance (window checks of M7), so this margin moves no run to another slot.
SLOT_TOLERANCE = timedelta(seconds=5)


class Refused(Exception):
    """A precondition failed; nothing was written."""


class UsageError(Exception):
    """An argument is not usable."""


class SourceError(Exception):
    """A read-only source could not be read."""


# --- Times ---------------------------------------------------------------------------------

_TIME = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})"
)
_ARG_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


def parse_time(value: object) -> datetime | None:
    """The UTC instant of an RFC 3339 text (``Z`` or an offset, fractions to nanoseconds
    cut to microseconds); None for anything else."""
    if not isinstance(value, str):
        return None
    match = _TIME.fullmatch(value.strip())
    if match is None:
        return None
    year, month, day, hour, minute, second = (int(match.group(index)) for index in range(1, 7))
    fraction = int((match.group(7) or "").ljust(6, "0")[:6])
    try:
        moment = datetime(year, month, day, hour, minute, second, fraction, tzinfo=UTC)
    except ValueError:
        return None
    zone = match.group(8)
    if zone != "Z":
        offset = timedelta(hours=int(zone[1:3]), minutes=int(zone[4:6]))
        moment = moment - offset if zone[0] == "+" else moment + offset
    return moment


def utc_text(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_micro(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def stamp_of(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def duration_text(seconds: float) -> str:
    whole = int(seconds)
    sign = "-" if whole < 0 else ""
    whole = abs(whole)
    return f"{sign}{whole // 3600} h {whole % 3600 // 60} min {whole % 60} s"


def parse_arg_time(text: str, name: str) -> datetime:
    moment = parse_time(text) if _ARG_TIME.fullmatch(text) else None
    if moment is None:
        raise UsageError(f"{name} must be a UTC time in the form 2026-11-15T09:20:57Z")
    return moment


def now_utc() -> datetime:
    return datetime.now(UTC)


def floor_to(moment: datetime, step: int) -> datetime:
    epoch = int(moment.timestamp())
    return datetime.fromtimestamp(epoch - epoch % step, UTC)


def ceil_to(moment: datetime, step: int) -> datetime:
    floor = floor_to(moment, step)
    return floor if floor == moment else floor + timedelta(seconds=step)


# --- Places --------------------------------------------------------------------------------


def place(root: Path, text: str, tops: Sequence[str]) -> Path:
    """An assignment-relative path under one of ``tops``: no absolute path, no parent
    traversal and no symbolic link on the way."""
    relative = Path(text)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise UsageError("use an assignment-relative path without parent traversal")
    posix = relative.as_posix()
    if not any(posix == top or posix.startswith(top + "/") for top in tops):
        raise UsageError("the path must be under " + " or ".join(tops))
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            raise UsageError("symbolic links are not allowed in these paths")
    return path


def relative_name(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def window_start(root: Path) -> datetime:
    """``window.start_utc`` of the M7 record of the window start."""
    data = json.loads((root / START_RECORD).read_text(encoding="utf-8"))
    window = data.get("window") if isinstance(data, dict) else None
    start = parse_time(window.get("start_utc")) if isinstance(window, dict) else None
    if start is None:
        raise Refused(f"{START_RECORD} holds no window.start_utc")
    return start


def freeze_facts(root: Path) -> dict[str, str]:
    """The image digest and build id that the M7 record froze; empty when unreadable."""
    try:
        data = json.loads((root / START_RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    freeze = data.get("freeze") if isinstance(data, dict) else None
    if not isinstance(freeze, dict):
        return {}
    facts = {
        "image_digest": freeze.get("image_digest"),
        "build_id": freeze.get("build_id_on_instance"),
    }
    return {key: value for key, value in facts.items() if isinstance(value, str)}


def end_records(root: Path) -> list[Path]:
    directory = root / EVIDENCE_DIR
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.glob(f"{END_PREFIX}*.json") if path.is_file())


# --- Output checks -------------------------------------------------------------------------


def dumps_line(record: Mapping[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def dumps_document(document: Mapping[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=True, indent=1) + "\n"


def output_problems(name: str, content: str, forbidden: Sequence[re.Pattern[str]]) -> list[str]:
    """Why ``content`` may not be written (never the offending value): not ASCII, a secret
    shape of ``scripts/workflow.py``, or an identifier the sanitizer should have replaced."""
    problems: list[str] = []
    if not content.isascii():
        problems.append(f"{name}: not ASCII")
    try:
        workflow.safe_text(content)
    except ValueError:
        problems.append(f"{name}: fails the ASCII and secret-shape check of workflow.py")
    for pattern in forbidden:
        if pattern.search(content):
            problems.append(f"{name}: an identifier that the sanitizer replaces is present")
    return problems


def write_new(path: Path, content: str) -> None:
    """Create ``path`` with ``content``; an existing file is never replaced."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="ascii") as stream:
        stream.write(content)


# --- Sanitizer -----------------------------------------------------------------------------

_HEX12 = re.compile(r"[0-9a-f]{12}")
_HEX16 = re.compile(r"[0-9a-f]{16}")
_HEX32 = re.compile(r"[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_UTC_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z")
_OBJECT_NAME = re.compile(r"[a-z]+(?:/[A-Za-z0-9_.:-]+)+")
_REQUEST_ID = re.compile(r"[0-9a-f-]{8,64}")
# Fields whose values are identifiers of a fixed form. A value of that form is kept after
# the literal replacements (a hex id may hold a run of digits); any other value is
# sanitized like free text.
STRUCTURAL: Mapping[str, re.Pattern[str]] = {
    "bootId": _HEX12,
    "boot_id": _HEX12,
    "buildId": _HEX12,
    "event_key_sha12": _HEX12,
    "id": _HEX16,
    "refs": _HEX16,
    "retry_of": _HEX16,
    "supersedes": _HEX16,
    "execution_id": _HEX32,
    "executionId": _HEX32,
    "requestId": _REQUEST_ID,
    "sha256": _SHA256,
    "imageDigest": _DIGEST,
    "snapshot_id": SNAPSHOT_ID,
    "previous_snapshot_id": SNAPSHOT_ID,
    "ts": _UTC_TEXT,
    "trigger_time": _UTC_TEXT,
    "delivery_time": _UTC_TEXT,
    "slotUtc": _UTC_TEXT,
    "created_utc": _UTC_TEXT,
    "lastTransitionTime": _UTC_TEXT,
    "googleTokenCreated": _UTC_TEXT,
    "name": _OBJECT_NAME,
}
_URL = re.compile(r"\b(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*://)(?P<authority>[^/\s\"'<>()]+)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_HOST = re.compile(
    r"(?<![A-Za-z0-9.-])(?:[A-Za-z0-9-]+\.)+"
    r"(?:run\.app|ts\.net|appspot\.com|googleusercontent\.com|internal)(?![A-Za-z0-9-])",
    re.I,
)
_IPV4 = re.compile(r"(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9.])")
_NUMERIC = re.compile(r"(?<![A-Za-z0-9])[0-9]{6,}(?![A-Za-z0-9])")
PLACEHOLDER_PROJECT = "<project>"
PLACEHOLDER_NUMBER = "<number>"
PLACEHOLDER_OPERATOR = "<operator>"
GENERIC_LOGINS: frozenset[str] = frozenset(
    {"root", "runner", "user", "ubuntu", "admin", "runneradmin", "docker", "nobody"}
)
MAX_TEXT_CHARS = 300
MAX_LIST_ITEMS = 50


class Sanitizer:
    """Replaces identifiers with placeholders and counts what it replaced (never values).

    Literals (the project id, the project number, the operator's login) are replaced
    everywhere, structural fields included. Then, outside a structural field of its fixed
    form: every URL authority (host, port and any user part) becomes ``<host>``, a mail
    address ``<email>``, a host of the instance, the tailnet or the metadata server
    ``<host>``, an IPv4 address ``<ip>`` and a run of 6 or more digits that is not part of
    a longer word ``<id>``.
    """

    RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
        ("url_host", _URL, r"\g<scheme><host>"),
        ("email", _EMAIL, "<email>"),
        ("host", _HOST, "<host>"),
        ("ipv4", _IPV4, "<ip>"),
        ("numeric_id", _NUMERIC, "<id>"),
    )

    def __init__(self, operator: str = "") -> None:
        self._literals: dict[str, str] = {}
        self._words: list[tuple[re.Pattern[str], str]] = []
        self.counts: Counter[str] = Counter()
        login = operator.strip()
        if len(login) >= 4 and login.lower() not in GENERIC_LOGINS:
            self._words.append(
                (
                    re.compile(rf"(?<![A-Za-z0-9]){re.escape(login)}(?![A-Za-z0-9])", re.I),
                    PLACEHOLDER_OPERATOR,
                )
            )

    def add_literal(self, value: str, placeholder: str) -> None:
        if len(value) >= 4:
            self._literals[value] = placeholder

    def literal_values(self) -> list[str]:
        return list(self._literals)

    def forbidden(self) -> list[re.Pattern[str]]:
        """Patterns that must not match any written output."""
        patterns = [re.compile(re.escape(value)) for value in self._literals]
        return [*patterns, *(pattern for pattern, _ in self._words)]

    def literals(self, text: str) -> str:
        for value in sorted(self._literals, key=len, reverse=True):
            if value in text:
                placeholder = self._literals[value]
                self.counts[placeholder] += text.count(value)
                text = text.replace(value, placeholder)
        for pattern, placeholder in self._words:
            text, found = pattern.subn(placeholder, text)
            if found:
                self.counts[placeholder] += found
        return text

    def text(self, value: str) -> str:
        text = self.literals(value)
        for name, pattern, replacement in self.RULES:
            text, found = pattern.subn(replacement, text)
            if found:
                self.counts[name] += found
        return text

    def value(self, item: object, key: str = "") -> object:
        """``item`` with every text sanitized; mappings and lists recursively."""
        if item is None or isinstance(item, (bool, int, float)):
            return item
        if isinstance(item, str):
            plain = self.literals(item)
            pattern = STRUCTURAL.get(key)
            if pattern is not None and pattern.fullmatch(plain):
                return plain
            return self.text(plain)[:MAX_TEXT_CHARS]
        if isinstance(item, Mapping):
            return {
                self.text(str(name)): self.value(inner, str(name)) for name, inner in item.items()
            }
        if isinstance(item, (list, tuple)):
            return [self.value(inner, key) for inner in list(item)[:MAX_LIST_ITEMS]]
        return self.text(str(item))[:MAX_TEXT_CHARS]


# --- Read-only cloud commands --------------------------------------------------------------


@dataclass(frozen=True)
class Result:
    code: int
    stdout: bytes
    stderr: bytes


Runner = Callable[[Sequence[str]], Result]

READ_ONLY_COMMANDS: tuple[tuple[str, ...], ...] = (
    ("gcloud", "logging", "read"),
    ("gcloud", "storage", "ls"),
    ("gcloud", "storage", "cat"),
    ("gcloud", "config", "get-value"),
    ("gcloud", "beta", "run", "instances", "describe"),
)
_CONDITIONS_FORMAT = "--format=json(status.conditions)"


def read_only(argv: Sequence[str]) -> bool:
    """True only for a command of the fixed read-only set that carries ``--quiet``; the
    instance description only with the conditions-only format."""
    words = tuple(argv)
    if "--quiet" not in words:
        return False
    for prefix in READ_ONLY_COMMANDS:
        if words[: len(prefix)] == prefix:
            return prefix[1] != "beta" or _CONDITIONS_FORMAT in words
    return False


def system_runner(argv: Sequence[str]) -> Result:
    if not read_only(argv):
        raise Refused("only the fixed read-only gcloud commands run")
    try:
        done = subprocess.run(
            list(argv), capture_output=True, timeout=COMMAND_TIMEOUT_SECONDS, check=False
        )
    except subprocess.TimeoutExpired:
        return Result(124, b"", b"timed out")
    except OSError as error:
        return Result(127, b"", type(error).__name__.encode("ascii"))
    return Result(done.returncode, done.stdout, done.stderr)


class Cloud:
    """The read-only commands of an export, each checked against the fixed set."""

    def __init__(self, runner: Runner, bucket: str) -> None:
        self._runner = runner
        self.bucket = bucket
        self.calls: Counter[str] = Counter()
        self.allowed_blobs: set[str] = set()
        self.mask: Callable[[str], str] = lambda text: text

    def run(self, label: str, argv: list[str]) -> Result:
        if not read_only(argv):
            raise Refused("only the fixed read-only gcloud commands run")
        self.calls[label] += 1
        return self._runner(argv)

    def failure(self, label: str, result: Result) -> SourceError:
        lines = result.stderr.decode("utf-8", "replace").strip().splitlines()
        detail = self.mask(lines[-1])[:200] if lines else ""
        return SourceError(f"{label}: gcloud exited {result.code} {detail}".strip())

    def project(self) -> str:
        result = self.run(
            "config get-value", ["gcloud", "config", "get-value", "project", "--quiet"]
        )
        text = result.stdout.decode("utf-8", "replace").strip()
        return text if result.code == 0 and PROJECT_ID.fullmatch(text) else ""

    def logging_read(self, query: str, limit: int) -> list[dict[str, Any]]:
        argv = [
            "gcloud",
            "logging",
            "read",
            query,
            "--order=asc",
            f"--limit={limit}",
            "--format=json",
            "--quiet",
        ]
        result = self.run("logging read", argv)
        if result.code != 0:
            raise self.failure("logging read", result)
        try:
            data = json.loads(result.stdout.decode("utf-8") or "[]")
        except ValueError as error:
            raise SourceError("logging read: the answer is not JSON") from error
        if not isinstance(data, list):
            raise SourceError("logging read: the answer is not a list")
        return [item for item in data if isinstance(item, dict)]

    def ls(self, path: str) -> list[str]:
        """Object names (bucket-relative) under ``path``; [] when nothing matches."""
        result = self.run(
            "storage ls", ["gcloud", "storage", "ls", f"gs://{self.bucket}/{path}", "--quiet"]
        )
        if result.code != 0:
            if b"matched no objects" in result.stderr:
                return []
            raise self.failure("storage ls", result)
        prefix = f"gs://{self.bucket}/"
        names: list[str] = []
        for line in result.stdout.decode("utf-8", "replace").splitlines():
            line = line.strip()
            if line.startswith(prefix):
                names.append(line[len(prefix) :])
        return names

    def cat(self, name: str) -> bytes:
        """A snapshot manifest, or a blob that a manifest names as a ledger day file."""
        blob = BLOB_OBJECT.fullmatch(name)
        allowed = MANIFEST_OBJECT.fullmatch(name) is not None or (
            blob is not None and blob.group(1) in self.allowed_blobs
        )
        if not allowed:
            raise Refused("only snapshot manifests and the ledger blobs they name are read")
        result = self.run(
            "storage cat", ["gcloud", "storage", "cat", f"gs://{self.bucket}/{name}", "--quiet"]
        )
        if result.code != 0:
            raise self.failure("storage cat", result)
        return result.stdout

    def conditions(self) -> list[dict[str, Any]]:
        argv = [
            "gcloud",
            "beta",
            "run",
            "instances",
            "describe",
            INSTANCE,
            f"--region={REGION}",
            _CONDITIONS_FORMAT,
            "--quiet",
        ]
        result = self.run("instances describe", argv)
        if result.code != 0:
            raise self.failure("instances describe", result)
        try:
            data = json.loads(result.stdout.decode("utf-8") or "{}")
        except ValueError as error:
            raise SourceError("instances describe: the answer is not JSON") from error
        status = data.get("status") if isinstance(data, dict) else None
        found = status.get("conditions") if isinstance(status, dict) else None
        return [item for item in found if isinstance(item, dict)] if isinstance(found, list) else []


def bucket_from(env: Mapping[str, str]) -> tuple[str, str]:
    """The state bucket and its numeric suffix (the project number) from ``A3_STATE_BUCKET``.

    Refused when the variable is unset, empty or not a bucket of this assignment; this runs
    before any path is built."""
    value = env.get(BUCKET_ENV, "").strip()
    if not value:
        raise Refused(f"{BUCKET_ENV} is unset or empty; no path was built")
    match = BUCKET_NAME.fullmatch(value)
    if match is None:
        raise Refused(f"{BUCKET_ENV} is not a state bucket of this assignment; no path was built")
    return value, match.group(1)


# --- Cloud Logging -------------------------------------------------------------------------


def kind_filter(kinds: Sequence[str]) -> str:
    return "jsonPayload.kind=(" + " OR ".join(f'"{kind}"' for kind in kinds) + ")"


LARGE_GROUPS: frozenset[str] = frozenset({"app", "sync"})
LOG_GROUPS: tuple[tuple[str, str], ...] = (
    ("app", kind_filter(APP_KINDS)),
    (
        "sync",
        kind_filter(SYNC_KINDS)
        + " AND jsonPayload.event=("
        + " OR ".join(f'"{event}"' for event in SYNC_EVENTS)
        + ")",
    ),
    ("platform", 'logName:"varlog%2Fsystem"'),
    (
        "requests",
        'logName:"run.googleapis.com%2Frequests" AND '
        "(httpRequest.status<200 OR httpRequest.status>=300)",
    ),
    ("audit", 'protoPayload.serviceName="run.googleapis.com"'),
)


def entry_key(entry: Mapping[str, Any]) -> str:
    return "|".join(str(entry.get(name, "")) for name in ("logName", "timestamp", "insertId"))


def read_log_group(
    cloud: Cloud,
    group_filter: str,
    since: datetime,
    until: datetime,
    *,
    limit: int = PAGE_LIMIT,
    slice_length: timedelta = SLICE,
) -> list[dict[str, Any]]:
    """Every entry of the instance that matches ``group_filter`` in [since, until],
    oldest first. The window is read in slices of ``slice_length``; a slice whose answer
    reaches ``limit`` is read on from the time of its last entry, and entries seen twice
    are kept once."""
    found: dict[str, dict[str, Any]] = {}
    start = since
    while start < until:
        end = min(start + slice_length, until)
        upper = f'timestamp<="{utc_text(end)}"' if end >= until else f'timestamp<"{utc_text(end)}"'
        cursor = utc_text(start)
        for _page in range(MAX_PAGES_PER_SLICE):
            query = f'{LOG_BASE} AND timestamp>="{cursor}" AND {upper} AND ({group_filter})'
            batch = cloud.logging_read(query, limit)
            new = 0
            for entry in batch:
                key = entry_key(entry)
                if key not in found:
                    found[key] = entry
                    new += 1
            if len(batch) < limit:
                break
            last = batch[-1].get("timestamp")
            if new == 0 or not isinstance(last, str) or parse_time(last) is None:
                raise SourceError("logging read: paging by time made no progress")
            cursor = last
        else:
            raise SourceError("logging read: too many pages in one slice")
        start = end
    stamped = [
        (moment, key, entry)
        for key, entry in found.items()
        if (moment := parse_time(entry.get("timestamp"))) is not None and since <= moment <= until
    ]
    stamped.sort(key=lambda item: (item[0], item[1]))
    return [entry for _, _, entry in stamped]


def literal_sources(entries: Iterable[Mapping[str, Any]]) -> set[str]:
    """Project ids named by the entries themselves (resource labels and log names)."""
    found: set[str] = set()
    for entry in entries:
        resource = entry.get("resource")
        labels = resource.get("labels") if isinstance(resource, dict) else None
        project = labels.get("project_id") if isinstance(labels, dict) else None
        if isinstance(project, str) and PROJECT_ID.fullmatch(project):
            found.add(project)
        name = entry.get("logName")
        if isinstance(name, str) and name.startswith("projects/"):
            part = name.split("/")[1]
            if PROJECT_ID.fullmatch(part):
                found.add(part)
    return found


def _pick(payload: Mapping[str, Any], fields: Sequence[str]) -> dict[str, Any]:
    return {name: payload[name] for name in fields if name in payload}


def _identifier_map(value: object) -> dict[str, Any]:
    """A map of identifier names to a scalar (a dependency or process state)."""
    if not isinstance(value, dict):
        return {}
    result: dict[str, Any] = {}
    for name, inner in value.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name):
            continue
        if isinstance(inner, dict):
            inner = inner.get("status", inner.get("state"))
        if inner is None or isinstance(inner, (str, bool, int, float)):
            result[name] = inner
    return result


def heartbeat_record(entry: Mapping[str, Any], moment: datetime) -> dict[str, Any]:
    payload = entry.get("jsonPayload")
    payload = payload if isinstance(payload, dict) else {}
    beat = payload.get("heartbeat")
    beat = beat if isinstance(beat, dict) else {}
    return {
        "ts": utc_micro(moment),
        "kind": HEARTBEAT,
        "bootId": payload.get("bootId") or beat.get("bootId"),
        "buildId": beat.get("buildId"),
        "imageDigest": beat.get("imageDigest"),
        "uptimeSeconds": beat.get("uptimeSeconds"),
        "status": beat.get("status"),
        "chatAvailable": beat.get("chatAvailable"),
        "dependencies": _identifier_map(beat.get("dependencies")),
        "processes": _identifier_map(beat.get("processes")),
        "restartSwitch": beat.get("restartSwitch"),
        "googleTokenCreated": beat.get("googleTokenCreated"),
    }


def app_record(entry: Mapping[str, Any], moment: datetime) -> tuple[str, dict[str, Any]] | None:
    payload = entry.get("jsonPayload")
    if not isinstance(payload, dict):
        return None
    kind = payload.get("kind")
    if not isinstance(kind, str) or kind not in FILE_OF_KIND:
        return None
    if kind == HEARTBEAT:
        return F_HEARTBEAT, heartbeat_record(entry, moment)
    record: dict[str, Any] = {
        "ts": utc_micro(moment),
        "kind": kind,
        "bootId": payload.get("bootId"),
        "component": payload.get("component"),
        **_pick(payload, FIELDS.get(kind, ())),
    }
    if kind == "restore":
        for name in ("skipped_snapshots", "skipped_files"):
            items = payload.get(name)
            record[f"{name}_count"] = len(items) if isinstance(items, list) else 0
    return FILE_OF_KIND[kind], record


def sync_record(entry: Mapping[str, Any], moment: datetime) -> dict[str, Any] | None:
    payload = entry.get("jsonPayload")
    if not isinstance(payload, dict) or payload.get("event") not in SYNC_EVENTS:
        return None
    return {
        "ts": utc_micro(moment),
        "kind": payload.get("kind"),
        "bootId": payload.get("bootId"),
        **_pick(payload, FIELDS["sync"]),
    }


def platform_record(entry: Mapping[str, Any], moment: datetime) -> dict[str, Any]:
    text = entry.get("textPayload")
    return {
        "ts": utc_micro(moment),
        "kind": "platform",
        "severity": entry.get("severity"),
        "text": text if isinstance(text, str) else "",
    }


def agent_family(agent: object) -> str:
    """The first product token of a user agent (``curl/8.7.1`` gives ``curl``)."""
    if not isinstance(agent, str):
        return ""
    match = re.match(r"[A-Za-z][A-Za-z0-9._-]{0,63}", agent.strip())
    return match.group(0) if match else ""


def request_record(entry: Mapping[str, Any], moment: datetime) -> dict[str, Any]:
    http = entry.get("httpRequest")
    http = http if isinstance(http, dict) else {}
    url = http.get("requestUrl")
    path = urllib.parse.urlsplit(url).path if isinstance(url, str) else ""
    latency = http.get("latency")
    seconds: float | None = None
    if isinstance(latency, str) and latency.endswith("s"):
        try:
            seconds = round(float(latency[:-1]), 6)
        except ValueError:
            seconds = None
    status = http.get("status")
    return {
        "ts": utc_micro(moment),
        "kind": "request",
        "method": http.get("requestMethod"),
        "path": path[:200],
        "status": status if isinstance(status, int) else None,
        "userAgentFamily": agent_family(http.get("userAgent")),
        "latencySeconds": seconds,
    }


def audit_record(entry: Mapping[str, Any], moment: datetime) -> dict[str, Any]:
    proto = entry.get("protoPayload")
    proto = proto if isinstance(proto, dict) else {}
    auth = proto.get("authenticationInfo")
    auth = auth if isinstance(auth, dict) else {}
    principal = any(
        isinstance(auth.get(name), str) and auth.get(name)
        for name in ("principalEmail", "principalSubject", "serviceAccountKeyName")
    ) or bool(auth.get("serviceAccountDelegationInfo"))
    log_name = entry.get("logName")
    suffix = log_name.rsplit("%2F", 1)[-1] if isinstance(log_name, str) else ""
    return {
        "ts": utc_micro(moment),
        "kind": "audit",
        "methodName": proto.get("methodName"),
        "log": suffix,
        "principalPresent": principal,
        "severity": entry.get("severity"),
    }


def condition_record(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "kind": "instance_condition",
        **_pick(
            item, ("type", "status", "state", "reason", "severity", "lastTransitionTime", "message")
        ),
    }


# --- The state bucket ----------------------------------------------------------------------


def heartbeat_objects(cloud: Cloud, since: datetime, until: datetime) -> list[dict[str, Any]]:
    """The heartbeat object names of every UTC day of the window, in the window."""
    records: list[tuple[datetime, dict[str, Any]]] = []
    day = since.date()
    while day <= until.date():
        for name in cloud.ls(f"{HEARTBEAT_PREFIX}/{day.strftime('%Y%m%d')}/"):
            match = HEARTBEAT_OBJECT.fullmatch(name)
            if match is None:
                continue
            moment = datetime.strptime(match.group(2), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            if since <= moment <= until:
                records.append(
                    (
                        moment,
                        {
                            "ts": utc_micro(moment),
                            "kind": "heartbeat_object",
                            "bootId": match.group(3),
                            "name": name,
                        },
                    )
                )
        day += timedelta(days=1)
    records.sort(key=lambda item: (item[0], item[1]["name"]))
    return [record for _, record in records]


def marker_objects(cloud: Cloud) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for name in cloud.ls(f"{STATE_PREFIX}/markers/**"):
        match = MARKER_OBJECT.fullmatch(name)
        if match is None:
            continue
        leaf = match.group(2)
        suffix = leaf.rsplit(".", 1)[-1] if "." in leaf else ""
        records.append(
            {
                "kind": "marker_object",
                "job": match.group(1),
                "slot": leaf.rsplit(".", 1)[0],
                "suffix": suffix,
                "name": name,
            }
        )
    return sorted(records, key=lambda record: str(record["name"]))


def event_key_hash(value: object) -> str:
    if not isinstance(value, str) or not value:
        return ""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def ledger_record(raw: object, stream: str) -> dict[str, Any] | None:
    """The kept fields of one ledger line: never ``text``, ``title``, ``session`` or the
    event key itself (only a short hash of it, for the duplicate check)."""
    if not isinstance(raw, dict) or parse_time(raw.get("ts")) is None:
        return None
    fields = ACTIVITY_FIELDS if stream == "activity" else DELIVERY_FIELDS
    record = {name: raw[name] for name in fields if name in raw}
    record["stream"] = stream
    if stream == "deliveries":
        digest = event_key_hash(raw.get("event_key"))
        if digest:
            record["event_key_sha12"] = digest
    return record


def read_ledger(
    cloud: Cloud,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """The snapshot listing, and the activity and deliveries records of the newest
    snapshot's ledger day files. Only those blobs are read, each checked against the
    digest the manifest gives. A snapshot pruned between the listing and the read is
    retried with the then newest one, at most ``LEDGER_ATTEMPTS`` times."""
    last_error: SourceError | None = None
    for _attempt in range(LEDGER_ATTEMPTS):
        names = cloud.ls(f"{STATE_PREFIX}/snapshots/")
        ids = sorted({match.group(0) for name in names if (match := SNAPSHOT_ID.search(name))})
        listing: list[dict[str, Any]] = [
            {"kind": "snapshot_object", "id": snapshot, "created_utc": utc_text(created)}
            for snapshot in ids
            if (created := _snapshot_time(snapshot)) is not None
        ]
        if not ids:
            raise SourceError("storage ls: no snapshot in the bucket")
        newest = ids[-1]
        try:
            manifest = json.loads(cloud.cat(f"{STATE_PREFIX}/snapshots/{newest}/manifest.json"))
            files = manifest.get("files") if isinstance(manifest, dict) else None
            if not isinstance(files, list):
                raise SourceError("storage cat: the manifest holds no file list")
            ledger_files = [
                item
                for item in files
                if isinstance(item, dict)
                and isinstance(item.get("path"), str)
                and LEDGER_PATH.fullmatch(item["path"])
                and isinstance(item.get("sha256"), str)
                and _SHA256.fullmatch(item["sha256"])
            ]
            cloud.allowed_blobs = {str(item["sha256"]) for item in ledger_files}
            activity: list[dict[str, Any]] = []
            deliveries: list[dict[str, Any]] = []
            verified: list[dict[str, Any]] = []
            for item in sorted(ledger_files, key=lambda value: str(value["path"])):
                digest = str(item["sha256"])
                body = cloud.cat(f"{STATE_PREFIX}/blobs/{digest}")
                if hashlib.sha256(body).hexdigest() != digest:
                    raise SourceError("storage cat: a ledger blob does not match its digest")
                path = str(item["path"])
                stream = "activity" if "/activity-" in path else "deliveries"
                for line in body.decode("utf-8", "replace").splitlines():
                    try:
                        raw = json.loads(line)
                    except ValueError:
                        continue
                    record = ledger_record(raw, stream)
                    if record is not None:
                        (activity if stream == "activity" else deliveries).append(record)
                verified.append({"path": path, "sha256": digest, "verified": True})
            listing.append(
                {
                    "kind": "manifest",
                    "id": newest,
                    "created_utc": manifest.get("created_utc"),
                    "files_in_manifest": len(files),
                    "ledger_files": verified,
                }
            )
            return listing, activity, deliveries
        except SourceError as error:
            last_error = error
        except ValueError as error:
            last_error = SourceError(f"storage cat: {type(error).__name__}")
    raise last_error or SourceError("storage cat: the ledger could not be read")


def _snapshot_time(snapshot: str) -> datetime | None:
    try:
        return datetime.strptime(snapshot[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


# --- export --------------------------------------------------------------------------------


def _span(records: Sequence[Mapping[str, Any]]) -> tuple[str | None, str | None]:
    moments = [moment for record in records if (moment := parse_time(record.get("ts"))) is not None]
    if not moments:
        return None, None
    return utc_text(min(moments)), utc_text(max(moments))


def export_command(
    root: Path,
    since_text: str,
    until_text: str,
    out_text: str | None,
    evidence_text: str,
    env: Mapping[str, str],
    runner: Runner,
    clock: Callable[[], datetime] = now_utc,
    *,
    limit: int = PAGE_LIMIT,
    slice_length: timedelta = SLICE,
    operator: str = "",
) -> int:
    bucket, number = bucket_from(env)
    since = parse_arg_time(since_text, "--since")
    until = parse_arg_time(until_text, "--until")
    started = clock()
    if until <= since:
        raise UsageError("--until must be later than --since")
    if until > started + timedelta(minutes=5):
        raise UsageError("--until lies in the future")
    stamp = stamp_of(started)
    out_dir = place(root, out_text or f"{EXPORT_PARENT}/export-{stamp}", (ARTIFACTS,))
    evidence_dir = place(root, evidence_text, (EVIDENCE_DIR, ARTIFACTS))
    summary_path = evidence_dir / f"{EXPORT_PREFIX}{stamp}.json"
    if out_dir.exists():
        raise Refused("the export directory exists already")
    if summary_path.exists():
        raise Refused("the export summary exists already")

    sanitizer = Sanitizer(operator)
    sanitizer.add_literal(number, PLACEHOLDER_NUMBER)
    cloud = Cloud(runner, bucket)
    cloud.mask = sanitizer.text
    project = cloud.project()
    if project:
        sanitizer.add_literal(project, PLACEHOLDER_PROJECT)

    outputs: dict[str, list[dict[str, Any]]] = {name: [] for name in FILES}
    errors: list[str] = []
    groups: list[dict[str, Any]] = []
    for group, group_filter in LOG_GROUPS:
        try:
            entries = read_log_group(
                cloud,
                group_filter,
                since,
                until,
                limit=limit,
                slice_length=slice_length if group in LARGE_GROUPS else until - since,
            )
        except SourceError as error:
            errors.append(sanitizer.text(str(error)))
            groups.append({"name": group, "filter": group_filter, "entries": None})
            continue
        for value in literal_sources(entries):
            sanitizer.add_literal(value, PLACEHOLDER_PROJECT)
        groups.append({"name": group, "filter": group_filter, "entries": len(entries)})
        for entry in entries:
            moment = parse_time(entry.get("timestamp"))
            if moment is None:
                continue
            if group == "app":
                routed = app_record(entry, moment)
                if routed is not None:
                    outputs[routed[0]].append(routed[1])
            elif group == "sync":
                record = sync_record(entry, moment)
                if record is not None:
                    outputs[F_SYNC].append(record)
            elif group == "platform":
                outputs[F_PLATFORM].append(platform_record(entry, moment))
            elif group == "requests":
                outputs[F_REQUESTS].append(request_record(entry, moment))
            else:
                outputs[F_AUDIT].append(audit_record(entry, moment))

    sources: dict[str, Any] = {}
    try:
        outputs[F_CONDITIONS] = [condition_record(item) for item in cloud.conditions()]
        sources["instance_conditions"] = "read with a conditions-only format"
    except SourceError as error:
        errors.append(sanitizer.text(str(error)))
        sources["instance_conditions"] = "not read"
    try:
        outputs[F_BUCKET_HEARTBEAT] = heartbeat_objects(cloud, since, until)
    except SourceError as error:
        errors.append(sanitizer.text(str(error)))
    try:
        outputs[F_BUCKET_MARKERS] = marker_objects(cloud)
    except SourceError as error:
        errors.append(sanitizer.text(str(error)))
    try:
        listing, activity, deliveries = read_ledger(cloud)
        outputs[F_BUCKET_SNAPSHOTS] = listing
        outputs[F_ACTIVITY] = [r for r in activity if _at_or_after(r, since)]
        outputs[F_DELIVERIES] = [r for r in deliveries if _at_or_after(r, since)]
    except SourceError as error:
        errors.append(sanitizer.text(str(error)))

    contents: dict[str, str] = {}
    for name in FILES:
        lines = [dumps_line(_as_dict(sanitizer.value(record))) for record in outputs[name]]
        contents[name] = "".join(line + "\n" for line in lines)
    forbidden = sanitizer.forbidden()
    problems = [
        problem
        for name, content in contents.items()
        for problem in output_problems(name, content, forbidden)
    ]
    if problems:
        for problem in problems:
            print(f"refused to write: {problem}", file=sys.stderr)
        return EXIT_FAILED

    manifest_record = next(
        (record for record in outputs[F_BUCKET_SNAPSHOTS] if record.get("kind") == "manifest"),
        None,
    )
    files = []
    for name in FILES:
        first, last = _span(outputs[name])
        files.append(
            {
                "name": name,
                "path": relative_name(root, out_dir / f"{name}.jsonl"),
                "records": len(outputs[name]),
                "first_utc": first,
                "last_utc": last,
                "sha256": hashlib.sha256(contents[name].encode("ascii")).hexdigest(),
            }
        )
    alerts = [
        record
        for record in outputs[F_DELIVERIES]
        if record.get("kind") in ("alert", "new_event") and _within(record, since, until)
    ]
    kinds_present = {
        "lifecycle": len(outputs[F_LIFECYCLE]),
        "heartbeat": len(outputs[F_HEARTBEAT]) + len(outputs[F_BUCKET_HEARTBEAT]),
        "routing": len(outputs[F_ROUTING]),
        "job": len(outputs[F_JOB]),
        "alert": len(alerts),
        "backup_or_restore": len(outputs[F_SYNC])
        + sum(1 for record in outputs[F_LIFECYCLE] if record.get("kind") == "restore"),
    }
    finished = clock()
    summary: dict[str, Any] = {
        "schema": "a3-m9-window-export-v1",
        "title": "Read-only export of the 48-hour window evidence (sanitized summary)",
        "tool": f"{TOOL} export",
        "bounds": {
            "since_utc": utc_text(since),
            "until_utc": utc_text(until),
            "length_seconds": int((until - since).total_seconds()),
            "length": duration_text((until - since).total_seconds()),
        },
        "started_utc": utc_text(started),
        "finished_utc": utc_text(finished),
        "complete": not errors,
        "source_errors": errors,
        "export_dir": relative_name(root, out_dir),
        "instance": {"name": INSTANCE, "region": REGION},
        "sources": {
            "cloud_logging": {
                "filter_base": LOG_BASE,
                "time_filter": "timestamp>=since AND timestamp<=until, read in slices of "
                f"{int(slice_length.total_seconds())} s (app and sync; the others in one), "
                f"paged by time at {limit} entries",
                "groups": groups,
            },
            "bucket": {
                "bucket": f"csci599-a3-state-{PLACEHOLDER_NUMBER}",
                "heartbeat_prefix": f"{HEARTBEAT_PREFIX}/<UTC date>/",
                "marker_prefix": f"{STATE_PREFIX}/markers/",
                "newest_snapshot": None
                if manifest_record is None
                else {
                    "id": manifest_record.get("id"),
                    "created_utc": manifest_record.get("created_utc"),
                    "files_in_manifest": manifest_record.get("files_in_manifest"),
                    "ledger_files": manifest_record.get("ledger_files"),
                },
                "state_blobs_read": len(cloud.allowed_blobs),
                "state_blobs_read_are": "the ledger day files of the newest snapshot only",
            },
            **sources,
        },
        "files": files,
        "kinds_present": {
            **kinds_present,
            "present": sum(1 for count in kinds_present.values() if count),
            "of": len(kinds_present),
        },
        "sanitizer": {
            "replaced": dict(sorted(sanitizer.counts.items())),
            "rules": [
                "project id -> <project>",
                "project number (bucket suffix) -> <number>",
                "URL authority -> <host>",
                "mail address -> <email>",
                "instance, tailnet and metadata host names -> <host>",
                "IPv4 address -> <ip>",
                "run of 6 or more digits outside a word -> <id>",
            ],
            "ascii_verified": True,
            "secret_shape_findings": 0,
            "identifiers_left": 0,
        },
        "privacy": {
            "message_text_kept": False,
            "audit_principals_kept": False,
            "request_hosts_queries_and_addresses_kept": False,
            "private_state_backups_copied": 0,
        },
        "read_only": {
            "commands": dict(sorted(cloud.calls.items())),
            "allowed": [" ".join(prefix) for prefix in READ_ONLY_COMMANDS],
            "always": "--quiet",
            "cloud_writes": 0,
        },
    }
    summary_text = dumps_document(summary)
    problems = output_problems("summary", summary_text, forbidden)
    if problems:
        for problem in problems:
            print(f"refused to write: {problem}", file=sys.stderr)
        return EXIT_FAILED
    out_dir.mkdir(parents=True, exist_ok=False)
    for name in FILES:
        write_new(out_dir / f"{name}.jsonl", contents[name])
    write_new(out_dir / EXPORT_SUMMARY, summary_text)
    write_new(summary_path, summary_text)
    print(f"export: {relative_name(root, out_dir)}")
    print(f"summary: {relative_name(root, summary_path)}")
    for item in files:
        print(
            f"  {item['name']}: {item['records']} records {item['first_utc']} .. {item['last_utc']}"
        )
    for message in errors:
        print(f"source not read: {message}", file=sys.stderr)
    return EXIT_OK if not errors else EXIT_OPEN


def _as_dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _at_or_after(record: Mapping[str, Any], since: datetime) -> bool:
    moment = parse_time(record.get("ts"))
    return moment is not None and moment >= since


def _within(record: Mapping[str, Any], since: datetime, until: datetime) -> bool:
    moment = parse_time(record.get("ts"))
    return moment is not None and since <= moment <= until


# --- end -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reading:
    utc: datetime
    source: str
    python_utc: datetime


DATE_COMMAND = ["date", "-u", "+%Y-%m-%dT%H:%M:%SZ"]
DATE_SOURCE = "date -u '+%Y-%m-%dT%H:%M:%SZ'"


def read_clock() -> Reading:
    """The clock reading of the end: ``date -u``, cross-checked with the Python clock."""
    python_utc = now_utc()
    try:
        done = subprocess.run(DATE_COMMAND, capture_output=True, text=True, timeout=10, check=False)
        text = done.stdout.strip() if done.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        text = ""
    moment = parse_time(text) if _ARG_TIME.fullmatch(text) else None
    if moment is None:
        return Reading(
            python_utc.replace(microsecond=0),
            "Python datetime.now(UTC) (date -u failed)",
            python_utc,
        )
    return Reading(moment, DATE_SOURCE, python_utc)


def end_command(root: Path, reading: Reading, *, dry_run: bool = False) -> int:
    start = window_start(root)
    existing = end_records(root)
    if existing:
        print(
            "refused: the window end is recorded already and is never recreated: "
            + ", ".join(relative_name(root, path) for path in existing),
            file=sys.stderr,
        )
        return EXIT_REFUSED
    earliest = start + WINDOW
    if reading.utc < earliest:
        remaining = (earliest - reading.utc).total_seconds()
        print(
            f"refused: {utc_text(reading.utc)} is earlier than the earliest end "
            f"{utc_text(earliest)} ({duration_text(remaining)} to go); nothing was written",
            file=sys.stderr,
        )
        return EXIT_REFUSED
    elapsed = (reading.utc - start).total_seconds()
    record = {
        "schema": "a3-m9-window-end-v1",
        "title": "End of the 48-hour window, read from the clock at the moment of recording",
        "tool": f"{TOOL} end",
        "window": {
            "start_utc": utc_text(start),
            "start_source": f"{START_RECORD} (window.start_utc)",
            "end_utc": utc_text(reading.utc),
            "end_source": reading.source,
            "clock": "the system clock of the machine that ran the command",
            "python_clock_utc": utc_micro(reading.python_utc),
            "clock_difference_seconds": round(
                (reading.utc - reading.python_utc).total_seconds(), 3
            ),
            "elapsed_seconds": int(elapsed),
            "elapsed": duration_text(elapsed),
            "required_seconds": int(WINDOW.total_seconds()),
            "length_rule": "end minus start at least 48 h 0 min 0 s (TEST_PLAN Section 13): met",
        },
        "minimum": (
            "The end is a minimum: the window ran at least from the start to this reading. It "
            "is recorded once, at the moment, and never recreated; a later reading never "
            "replaces it."
        ),
        "next": (
            "Export within 60 minutes with these bounds (T-MEM-12): python3 scripts/m9_window.py "
            f"export --since {utc_text(start)} --until {utc_text(reading.utc)}"
        ),
    }
    text = dumps_document(record)
    problems = output_problems("end record", text, [])
    if problems:
        for problem in problems:
            print(f"refused to write: {problem}", file=sys.stderr)
        return EXIT_FAILED
    if dry_run:
        print("dry run: nothing written")
        print(text, end="")
        return EXIT_OK
    path = root / EVIDENCE_DIR / f"{END_PREFIX}{stamp_of(reading.utc)}.json"
    write_new(path, text)
    print(relative_name(root, path))
    print(text, end="")
    return EXIT_OK


# --- reconcile: loading --------------------------------------------------------------------


@dataclass
class ExportData:
    directory: str
    summary: dict[str, Any]
    summary_sha256: str
    since: datetime
    until: datetime
    started: datetime | None
    records: dict[str, list[dict[str, Any]]]


def load_export(root: Path, text: str) -> ExportData:
    directory = place(root, text, (ARTIFACTS,))
    summary_path = directory / EXPORT_SUMMARY
    if not summary_path.is_file():
        raise Refused("the export directory holds no export.json")
    raw = summary_path.read_bytes()
    summary = json.loads(raw.decode("ascii"))
    if not isinstance(summary, dict) or summary.get("schema") != "a3-m9-window-export-v1":
        raise Refused("export.json is not an export summary of this tool")
    bounds = summary.get("bounds")
    bounds = bounds if isinstance(bounds, dict) else {}
    since = parse_time(bounds.get("since_utc"))
    until = parse_time(bounds.get("until_utc"))
    if since is None or until is None:
        raise Refused("export.json holds no bounds")
    records: dict[str, list[dict[str, Any]]] = {name: [] for name in FILES}
    listed = summary.get("files")
    for item in listed if isinstance(listed, list) else []:
        name = item.get("name") if isinstance(item, dict) else None
        if name not in records:
            continue
        path = directory / f"{name}.jsonl"
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != item.get("sha256"):
            raise Refused(f"{name}.jsonl does not match the digest in export.json")
        records[str(name)] = [
            value
            for line in content.decode("ascii").splitlines()
            if line.strip() and isinstance(value := json.loads(line), dict)
        ]
    return ExportData(
        relative_name(root, directory),
        summary,
        hashlib.sha256(raw).hexdigest(),
        since,
        until,
        parse_time(summary.get("started_utc")),
        records,
    )


def _text(record: Mapping[str, Any], name: str) -> str:
    value = record.get(name)
    return value if isinstance(value, str) else ""


def _number(record: Mapping[str, Any], name: str) -> float | None:
    value = record.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _time(record: Mapping[str, Any], name: str = "ts") -> datetime | None:
    return parse_time(record.get(name))


def _timed(records: Iterable[Mapping[str, Any]]) -> list[tuple[datetime, Mapping[str, Any]]]:
    found = [(moment, record) for record in records if (moment := _time(record)) is not None]
    found.sort(key=lambda item: item[0])
    return found


# --- reconcile: heartbeat gaps -------------------------------------------------------------


@dataclass(frozen=True)
class Beat:
    ts: datetime
    boot: str


@dataclass(frozen=True)
class Gap:
    start: datetime
    end: datetime
    boot_before: str
    boot_after: str
    planned: bool
    limit: float
    edge: str

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()

    @property
    def over(self) -> bool:
        return self.seconds > self.limit

    def as_json(self) -> dict[str, Any]:
        return {
            "seconds": round(self.seconds, 1),
            "from_utc": utc_micro(self.start),
            "to_utc": utc_micro(self.end),
            "kind": "planned_restart_slot" if self.planned else "normal",
            "limit": self.limit,
            "boot_before": self.boot_before or None,
            "boot_after": self.boot_after or None,
            "edge": self.edge or None,
        }


def is_planned(before: Beat, after: Beat, planned: Sequence[Beat]) -> bool:
    """A gap is a planned-restart slot when a ``planned_restart`` line lies in it, or when
    the boot changes across it after a boot that logged one."""
    if any(before.ts <= line.ts <= after.ts for line in planned):
        return True
    return (
        bool(before.boot)
        and before.boot != after.boot
        and any(line.boot == before.boot for line in planned)
    )


def heartbeat_gaps(
    beats: Sequence[Beat],
    since: datetime,
    until: datetime,
    planned: Sequence[Beat],
    planned_limit: float,
    normal_limit: float,
) -> list[Gap]:
    """Every gap between consecutive heartbeats in the window, with the gap from the window
    start to the first heartbeat and from the last heartbeat to the window end."""
    ordered = sorted((beat for beat in beats if since <= beat.ts <= until), key=lambda b: b.ts)
    points = [Beat(since, ""), *ordered, Beat(until, "")]
    gaps: list[Gap] = []
    for index in range(len(points) - 1):
        before, after = points[index], points[index + 1]
        planned_gap = is_planned(before, after, planned)
        edge = "window_start" if index == 0 else "window_end" if index == len(points) - 2 else ""
        gaps.append(
            Gap(
                before.ts,
                after.ts,
                before.boot,
                after.boot,
                planned_gap,
                planned_limit if planned_gap else normal_limit,
                edge,
            )
        )
    return gaps


def gap_report(gaps: Sequence[Gap], beats: int) -> dict[str, Any]:
    planned = [gap.seconds for gap in gaps if gap.planned]
    normal = [gap.seconds for gap in gaps if not gap.planned]
    return {
        "heartbeats": beats,
        "gaps": len(gaps),
        "planned_restart_slots": len(planned),
        "max_planned_seconds": round(max(planned), 1) if planned else None,
        "max_normal_seconds": round(max(normal), 1) if normal else None,
        "largest": [gap.as_json() for gap in sorted(gaps, key=lambda g: -g.seconds)[:10]],
        "over_limit": [gap.as_json() for gap in gaps if gap.over],
    }


# --- reconcile: restarts -------------------------------------------------------------------


@dataclass(frozen=True)
class RestartGap:
    last_beat: datetime
    first_beat: datetime
    old_boot: str
    new_boot: str
    planned: bool
    shutdown: datetime | None
    boot_complete: datetime | None

    @property
    def down_from(self) -> datetime:
        return self.shutdown if self.shutdown is not None else self.last_beat

    @property
    def up_at(self) -> datetime:
        return self.boot_complete if self.boot_complete is not None else self.first_beat

    def holds(self, moment: datetime) -> bool:
        return self.last_beat <= moment <= self.up_at


class Lifecycle:
    """The lifecycle lines indexed by boot."""

    def __init__(self, records: Sequence[Mapping[str, Any]]) -> None:
        self.lines = _timed(records)
        self.by_boot: dict[str, list[tuple[datetime, Mapping[str, Any]]]] = defaultdict(list)
        for moment, record in self.lines:
            self.by_boot[_text(record, "bootId")].append((moment, record))

    def first(self, boot: str, kind: str) -> tuple[datetime, Mapping[str, Any]] | None:
        return next(((m, r) for m, r in self.by_boot.get(boot, []) if r.get("kind") == kind), None)

    def of_kind(self, kind: str) -> list[tuple[datetime, Mapping[str, Any]]]:
        return [(m, r) for m, r in self.lines if r.get("kind") == kind]


def restart_gaps(
    beats: Sequence[Beat], lifecycle: Lifecycle, planned: Sequence[Beat]
) -> list[RestartGap]:
    ordered = sorted(beats, key=lambda b: b.ts)
    found: list[RestartGap] = []
    for before, after in zip(ordered, ordered[1:], strict=False):
        if before.boot == after.boot:
            continue
        shutdown = lifecycle.first(before.boot, "shutdown_begin")
        complete = lifecycle.first(after.boot, "boot_complete")
        found.append(
            RestartGap(
                before.ts,
                after.ts,
                before.boot,
                after.boot,
                is_planned(before, after, planned),
                shutdown[0] if shutdown else None,
                complete[0] if complete else None,
            )
        )
    return found


def restart_list(
    lifecycle: Lifecycle, gaps: Sequence[RestartGap], since: datetime, until: datetime
) -> list[dict[str, Any]]:
    """Every shutdown in the window with its kind, timing and the following boot."""
    items: list[dict[str, Any]] = []
    startups = lifecycle.of_kind("startup")
    for moment, line in lifecycle.of_kind("shutdown_begin"):
        if not since <= moment <= until:
            continue
        boot = _text(line, "bootId")
        planned_line = lifecycle.first(boot, "planned_restart")
        if planned_line is not None or _text(line, "reason") == "planned_restart":
            kind = "planned_restart"
        elif _text(line, "signal") == "SIGTERM":
            kind = "platform_replacement"
        else:
            kind = "stop"
        complete = lifecycle.first(boot, "shutdown_complete")
        new = next(((m, r) for m, r in startups if m > moment and _text(r, "bootId") != boot), None)
        new_boot = _text(new[1], "bootId") if new else ""
        booted = lifecycle.first(new_boot, "boot_complete") if new_boot else None
        restore = lifecycle.first(new_boot, "restore") if new_boot else None
        aligned = lifecycle.first(new_boot, "gateway_start_aligned") if new_boot else None
        gap = next((g for g in gaps if g.old_boot == boot), None)
        items.append(
            {
                "kind": kind,
                "boot": boot or None,
                "slot_utc": _text(planned_line[1], "slotUtc") or None if planned_line else None,
                "planned_restart_line_utc": utc_micro(planned_line[0]) if planned_line else None,
                "shutdown_begin_utc": utc_micro(moment),
                "reason": _text(line, "reason") or None,
                "signal": line.get("signal"),
                "shutdown_seconds": _number(complete[1], "seconds") if complete else None,
                "exit_status": complete[1].get("exitStatus") if complete else None,
                "new_boot": new_boot or None,
                "restore_outcome": _text(restore[1], "outcome") or None if restore else None,
                "restore_files": restore[1].get("files_restored") if restore else None,
                "gateway_alignment_wait_seconds": _number(aligned[1], "waitSeconds")
                if aligned
                else None,
                "boot_complete_utc": utc_micro(booted[0]) if booted else None,
                "down_seconds": round((booted[0] - moment).total_seconds(), 1) if booted else None,
                "heartbeat_gap_seconds": round((gap.first_beat - gap.last_beat).total_seconds(), 1)
                if gap
                else None,
            }
        )
    return items


# --- reconcile: jobs -----------------------------------------------------------------------


@dataclass(frozen=True)
class Definitions:
    zone: ZoneInfo
    zone_name: str
    briefing: time
    recap: time
    watcher_step: int
    watcher_schedule: str
    grace: timedelta
    briefing_job: str
    recap_job: str
    watcher_job: str


def job_definitions() -> Definitions:
    module = _load_registration()
    schedule = str(module.WATCHER_SCHEDULE)
    match = re.fullmatch(r"\*/([1-9][0-9]?) \* \* \* \*", schedule)
    if match is None or 60 % int(match.group(1)):
        raise Refused("the watcher schedule in registration.py is not every N minutes")
    return Definitions(
        ZoneInfo(str(module.DEFAULT_TIMEZONE)),
        str(module.DEFAULT_TIMEZONE),
        module.DEFAULT_BRIEFING_TIME,
        module.DEFAULT_RECAP_TIME,
        int(match.group(1)) * 60,
        schedule,
        timedelta(minutes=int(module.DAILY_GRACE_MINUTES)),
        str(module.BRIEFING_JOB),
        str(module.RECAP_JOB),
        str(module.WATCHER_JOB),
    )


@dataclass(frozen=True)
class Run:
    job: str
    trigger: str
    outcome: str
    finished: datetime
    started: datetime
    execution: str
    catch_up: bool
    taken_slot: str

    def as_json(self) -> dict[str, Any]:
        return {
            "finished_utc": utc_micro(self.finished),
            "trigger": self.trigger,
            "outcome": self.outcome,
            "catchUp": self.catch_up,
            "executionId": self.execution or None,
        }


def job_runs(records: Sequence[Mapping[str, Any]]) -> list[Run]:
    runs: list[Run] = []
    for moment, record in _timed(records):
        latency = _number(record, "latencyMs") or 0.0
        runs.append(
            Run(
                _text(record, "job"),
                _text(record, "trigger"),
                _text(record, "outcome"),
                moment,
                moment - timedelta(milliseconds=max(0.0, latency)),
                _text(record, "executionId"),
                record.get("catchUp") is True,
                _text(record, "takenSlot"),
            )
        )
    return runs


def slot_of(run: Run, step: int) -> datetime:
    """The grid slot a run belongs to: the slot its start lies in (``SLOT_TOLERANCE``)."""
    return floor_to(run.started + SLOT_TOLERANCE, step)


def in_daily_slot(run: Run, slot: datetime, grace: timedelta) -> bool:
    return slot - SLOT_TOLERANCE <= run.started <= slot + grace


def daily_slots(since: datetime, until: datetime, at: time, zone: ZoneInfo) -> list[datetime]:
    slots: list[datetime] = []
    day = since.astimezone(zone).date() - timedelta(days=1)
    while day <= until.astimezone(zone).date() + timedelta(days=1):
        slot = datetime.combine(day, at, zone).astimezone(UTC)
        if since <= slot < until:
            slots.append(slot)
        day += timedelta(days=1)
    return slots


def slot_from_text(text: str, zone: ZoneInfo) -> datetime | None:
    """A daily slot name (``2026-11-16T08:00`` or the marker form ``2026-11-16T08-00``)."""
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2})[:-](\d{2})", text)
    if match is None:
        return None
    try:
        day = date.fromisoformat(match.group(1))
        return datetime.combine(
            day, time(int(match.group(2)), int(match.group(3))), zone
        ).astimezone(UTC)
    except ValueError:
        return None


@dataclass
class Ledger:
    handed: list[Mapping[str, Any]]
    deliveries: list[Mapping[str, Any]]
    by_execution: dict[str, list[Mapping[str, Any]]]
    by_ref: dict[str, list[Mapping[str, Any]]]
    delivery_by_execution: dict[str, list[Mapping[str, Any]]]
    snapshot_utc: datetime | None

    @classmethod
    def of(cls, records: Sequence[Mapping[str, Any]], snapshot_utc: datetime | None) -> Ledger:
        handed = [r for r in records if r.get("kind") in HANDED_KINDS]
        deliveries = [r for r in records if r.get("kind") == "delivery"]
        by_execution: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for record in handed:
            by_execution[_text(record, "execution_id")].append(record)
        by_ref: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        delivery_by_execution: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for record in deliveries:
            refs = record.get("refs")
            for ref in refs if isinstance(refs, list) else []:
                if isinstance(ref, str):
                    by_ref[ref].append(record)
            if _text(record, "execution_id"):
                delivery_by_execution[_text(record, "execution_id")].append(record)
        return cls(handed, deliveries, by_execution, by_ref, delivery_by_execution, snapshot_utc)

    def deliveries_of(
        self, records: Sequence[Mapping[str, Any]], execution: str
    ) -> list[Mapping[str, Any]]:
        found: dict[str, Mapping[str, Any]] = {}
        for record in records:
            for delivery in self.by_ref.get(_text(record, "id"), []):
                found[_text(delivery, "id") or dumps_line(delivery)] = delivery
        for delivery in self.delivery_by_execution.get(execution, []) if execution else []:
            found[_text(delivery, "id") or dumps_line(delivery)] = delivery
        return list(found.values())

    def outcome_of(self, record: Mapping[str, Any]) -> str:
        """The newest delivery outcome recorded for a handed-over record, or ""."""
        found = _timed(self.by_ref.get(_text(record, "id"), []))
        return _text(found[-1][1], "outcome") if found else ""


def pair_run(run: Run, ledger: Ledger) -> dict[str, Any]:
    """One delivered run against the deliveries ledger: exactly one delivery record with a
    final outcome. A ``queued`` record is not final (the ledger's own reader lets a later
    final outcome replace it), so it neither pairs a run nor makes a duplicate."""
    records = ledger.by_execution.get(run.execution, []) if run.execution else []
    every = ledger.deliveries_of(records, run.execution)
    found = [delivery for delivery in every if _text(delivery, "outcome") != QUEUED]
    recent = (
        ledger.snapshot_utc is not None and run.finished > ledger.snapshot_utc - PENDING_DELIVERY
    )
    item: dict[str, Any] = {
        "job": run.job,
        **run.as_json(),
        "records": len(records),
        "delivery_records": len(found),
        "queued_records": len(every) - len(found),
    }
    if ledger.snapshot_utc is not None and run.finished > ledger.snapshot_utc:
        item["status"] = "after_ledger_snapshot"
    elif not records:
        item["status"] = "pending" if recent else "no_handed_over_record"
    elif not found:
        item["status"] = "pending" if recent or every else "missing_delivery_record"
    elif len(found) > 1:
        item["status"] = "duplicate_delivery_records"
    else:
        outcome = _text(found[0], "outcome")
        item["delivery_outcome"] = outcome
        if outcome == "delivered":
            item["status"] = "paired"
        else:
            retried = [
                other
                for other in ledger.handed
                if _text(other, "retry_of") in {_text(record, "id") for record in records}
                and ledger.outcome_of(other) == "delivered"
            ]
            item["status"] = "delivered_on_retry" if retried else "not_delivered"
    return item


PAIRING_FAILURES = frozenset(
    {
        "no_handed_over_record",
        "missing_delivery_record",
        "duplicate_delivery_records",
        "not_delivered",
    }
)
PAIRING_OPEN = frozenset({"pending", "after_ledger_snapshot"})


def daily_report(
    job: str,
    at: time,
    defs: Definitions,
    runs: Sequence[Run],
    ledger: Ledger,
    markers: Sequence[Mapping[str, Any]],
    since: datetime,
    until: datetime,
) -> dict[str, Any]:
    slots_out: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    for slot in daily_slots(since, until, at, defs.zone):
        local = slot.astimezone(defs.zone)
        name = local.strftime("%Y-%m-%dT%H-%M")
        delivered = [
            run
            for run in runs
            if run.job == job
            and run.outcome == "delivered"
            and (
                (run.trigger == "schedule" and in_daily_slot(run, slot, defs.grace))
                or slot_from_text(run.taken_slot, defs.zone) == slot
            )
        ]
        attempts = [
            run
            for run in runs
            if run.job == job and run.trigger == "schedule" and in_daily_slot(run, slot, defs.grace)
        ]
        if len(delivered) == 1:
            status = "delivered"
        elif len(delivered) > 1:
            status = "duplicate"
        elif slot + defs.grace > until:
            status = "open"
        else:
            status = "missed"
        counts[status] += 1
        suffixes = {
            _text(m, "suffix")
            for m in markers
            if _text(m, "job") == job and _text(m, "slot") == name
        }
        slots_out.append(
            {
                "slot_utc": utc_text(slot),
                "slot_local": local.strftime("%Y-%m-%dT%H:%M %Z"),
                "status": status,
                "runs": [run.as_json() for run in delivered],
                "attempts_in_grace": [run.as_json() for run in attempts if run not in delivered],
                "delivery": [pair_run(run, ledger) for run in delivered],
                "markers": {"claim": "claim" in suffixes, "done": "done" in suffixes},
            }
        )
    verdict = PASS
    if counts["missed"] or counts["duplicate"]:
        verdict = FAIL
    elif counts["open"]:
        verdict = OPEN
    pairing_bad = [
        item
        for slot in slots_out
        for item in slot["delivery"]
        if item["status"] in PAIRING_FAILURES
    ]
    if pairing_bad:
        verdict = FAIL
    markers_missing = [
        slot["slot_utc"]
        for slot in slots_out
        if slot["status"] == "delivered"
        and not (slot["markers"]["claim"] and slot["markers"]["done"])
    ]
    return {
        "verdict": verdict,
        "expected": len(slots_out),
        "delivered": counts["delivered"],
        "open": counts["open"],
        "missed": counts["missed"],
        "duplicate": counts["duplicate"],
        "delivered_slots_without_claim_and_done_markers": markers_missing,
        "slots": slots_out,
    }


def watcher_report(
    defs: Definitions,
    runs: Sequence[Run],
    gaps: Sequence[RestartGap],
    since: datetime,
    until: datetime,
) -> dict[str, Any]:
    """The watcher on its grid: every slot of the schedule in the window has exactly one
    scheduled run that started inside it. A slot without one inside a restart gap is
    expected-missed and passes when the first run after the boot started within one
    interval of ``boot_complete`` (the catch-up). Raw intervals are reported as well; the
    start of a run jitters by a few seconds around its slot, so a raw interval of a little
    over the step is no missed slot."""
    step = defs.watcher_step
    scheduled = sorted(
        (run for run in runs if run.job == defs.watcher_job and run.trigger == "schedule"),
        key=lambda run: run.started,
    )
    by_slot: dict[datetime, list[Run]] = defaultdict(list)
    for run in scheduled:
        by_slot[slot_of(run, step)].append(run)
    first = ceil_to(since, step)
    expected: list[datetime] = []
    slot = first
    while slot < until:
        expected.append(slot)
        slot += timedelta(seconds=step)
    missed: list[dict[str, Any]] = []
    caught: list[dict[str, Any]] = []
    open_slots: list[str] = []
    matched = 0
    for slot in expected:
        if by_slot.get(slot):
            matched += 1
            continue
        if slot + timedelta(seconds=step) > until:
            open_slots.append(utc_text(slot))
            continue
        gap = next((g for g in gaps if g.down_from <= slot < g.up_at), None)
        if gap is not None:
            after = next((run for run in scheduled if run.started >= gap.up_at), None)
            if after is not None and (after.started - gap.up_at).total_seconds() <= step:
                caught.append(
                    {
                        "slot_utc": utc_text(slot),
                        "boot_complete_utc": utc_micro(gap.up_at),
                        "catch_up_run_utc": utc_micro(after.finished),
                        "catch_up_after_seconds": round(
                            (after.started - gap.up_at).total_seconds(), 1
                        ),
                    }
                )
                continue
        missed.append({"slot_utc": utc_text(slot), "in_restart_gap": gap is not None})
    duplicates = [
        {"slot_utc": utc_text(slot), "runs": len(items)}
        for slot, items in sorted(by_slot.items())
        if len(items) > 1
    ]
    intervals: list[tuple[float, bool]] = []
    for before, after in zip(scheduled, scheduled[1:], strict=False):
        spans = any(before.finished < gap.up_at <= after.finished for gap in gaps)
        intervals.append(((after.finished - before.finished).total_seconds(), spans))
    outside = [seconds for seconds, spans in intervals if not spans]
    verdict = FAIL if missed or duplicates else PASS
    return {
        "verdict": verdict,
        "rule": (
            f"every {step} s slot of {defs.watcher_schedule} ({defs.zone_name}) from the first "
            "slot at or after the window start has exactly one scheduled run started inside it; "
            "a slot inside a restart gap without one is expected-missed and passes with a run "
            f"within {step} s after boot_complete (catch-up)"
        ),
        "runs": len(scheduled),
        "runs_in_window_before_first_slot": sum(
            1 for run in scheduled if slot_of(run, step) < first
        ),
        "expected_slots": len(expected),
        "matched_slots": matched,
        "open_slots_at_export_end": open_slots,
        "expected_missed_with_catch_up": caught,
        "missed_slots": missed,
        "duplicate_slots": duplicates,
        "outcomes": dict(Counter(run.outcome for run in scheduled)),
        "catch_up_flag_runs": sum(1 for run in scheduled if run.catch_up),
        "raw_intervals": {
            "count": len(intervals),
            "min_seconds": round(min(s for s, _ in intervals), 1) if intervals else None,
            "max_seconds": round(max(s for s, _ in intervals), 1) if intervals else None,
            "over_step": sum(1 for s, _ in intervals if s > step),
            "over_step_outside_restart_gaps": sum(1 for s in outside if s > step),
            "max_outside_restart_gaps_seconds": round(max(outside), 1) if outside else None,
            "over_step_spanning_restart_gaps": sum(
                1 for s, spans in intervals if spans and s > step
            ),
            "note": "finish-to-finish times of consecutive runs, for information; the verdict "
            "is the grid rule above",
        },
    }


def pairing_report(
    runs: Sequence[Run], ledger: Ledger, since: datetime, until: datetime
) -> dict[str, Any]:
    delivered = [
        run for run in runs if run.outcome == "delivered" and since <= run.finished <= until
    ]
    items = [pair_run(run, ledger) for run in delivered]
    status = Counter(item["status"] for item in items)
    bad = [item for item in items if item["status"] in PAIRING_FAILURES]
    pending = [item for item in items if item["status"] in PAIRING_OPEN]
    verdict = FAIL if bad else OPEN if pending else PASS
    return {
        "verdict": verdict,
        "rule": "each delivered run (job_run line, outcome delivered) has exactly one delivery "
        "record in the deliveries ledger, through its handed-over records or its execution id",
        "ledger_snapshot_utc": utc_text(ledger.snapshot_utc) if ledger.snapshot_utc else None,
        "delivered_runs": len(items),
        "by_status": dict(status),
        "by_job": dict(Counter(item["job"] for item in items)),
        "problems": bad,
        "pending": pending,
    }


def duplicate_report(
    ledger: Ledger, zone: ZoneInfo, since: datetime, until: datetime
) -> dict[str, Any]:
    """Handed-over records delivered more than once: an alert or a new event of one event
    (by the hash of its event key), or a scheduled briefing or recap of one local day;
    superseded records and resends after a failed delivery are left out."""
    superseded = {_text(r, "supersedes") for r in ledger.handed if _text(r, "supersedes")}
    groups: dict[tuple[str, str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for record in ledger.handed:
        if not _within(record, since, until) or _text(record, "id") in superseded:
            continue
        if _text(record, "retry_of"):
            continue
        if ledger.outcome_of(record) != "delivered":
            continue
        kind = _text(record, "kind")
        moment = _time(record)
        if kind in ("alert", "new_event"):
            key = _text(record, "event_key_sha12")
            if key:
                groups[(kind, _text(record, "alert_kind"), key)].append(record)
        elif _text(record, "trigger") == "schedule" and moment is not None:
            groups[(kind, "", moment.astimezone(zone).date().isoformat())].append(record)
    duplicates = [
        {
            "kind": key[0],
            "alert_kind": key[1] or None,
            "records": len(items),
            "first_utc": _text(items[0], "ts"),
        }
        for key, items in sorted(groups.items())
        if len(items) > 1
    ]
    per_execution = [
        {"execution_id": execution, "delivery_records": len(final)}
        for execution, items in sorted(ledger.delivery_by_execution.items())
        if len(final := [item for item in items if _text(item, "outcome") != QUEUED]) > 1
    ]
    return {
        "verdict": FAIL if duplicates or per_execution else PASS,
        "duplicate_handed_over_groups": duplicates,
        "executions_with_several_delivery_records": per_execution,
    }


# --- reconcile: the other rules ------------------------------------------------------------


def production_report(
    heartbeats: Sequence[Mapping[str, Any]],
    audit: Sequence[Mapping[str, Any]],
    lifecycle: Lifecycle,
    expected: Mapping[str, str],
) -> dict[str, Any]:
    digests = Counter(_text(r, "imageDigest") or "<missing>" for r in heartbeats)
    builds = Counter(_text(r, "buildId") or "<missing>" for r in heartbeats)
    replace = [r for r in audit if _text(r, "methodName").endswith("Instances.ReplaceInstance")]
    with_principal = [r for r in audit if r.get("principalPresent") is True]
    unexpected = [
        r
        for r in audit
        if r.get("principalPresent") is not True
        and not (
            _text(r, "methodName").endswith("Instances.ReplaceInstance")
            and _text(r, "log") == "system_event"
        )
    ]
    one_digest = len(digests) == 1 and "<missing>" not in digests
    one_build = len(builds) == 1 and "<missing>" not in builds
    matches = (not expected.get("image_digest") or set(digests) == {expected["image_digest"]}) and (
        not expected.get("build_id") or set(builds) == {expected["build_id"]}
    )
    verdict = (
        PASS
        if heartbeats
        and one_digest
        and one_build
        and matches
        and not with_principal
        and not unexpected
        else FAIL
    )
    if not heartbeats:
        verdict = NOT_SHOWN
    switch = Counter(_text(r, "restartSwitch") or "<missing>" for r in heartbeats)
    return {
        "verdict": verdict,
        "heartbeats_checked": len(heartbeats),
        "image_digests": [{"value": k, "heartbeats": v} for k, v in digests.most_common()],
        "build_ids": [{"value": k, "heartbeats": v} for k, v in builds.most_common()],
        "frozen_image_digest": expected.get("image_digest"),
        "frozen_build_id": expected.get("build_id"),
        "matches_freeze_record": matches,
        "audit": {
            "lines": len(audit),
            "system_event_replace_instance_without_principal": sum(
                1
                for r in replace
                if r.get("principalPresent") is not True and _text(r, "log") == "system_event"
            ),
            "operator_actions_with_principal": [
                {"ts": _text(r, "ts"), "methodName": _text(r, "methodName"), "log": _text(r, "log")}
                for r in with_principal
            ],
            "unexpected_without_principal": [
                {"ts": _text(r, "ts"), "methodName": _text(r, "methodName"), "log": _text(r, "log")}
                for r in unexpected
            ],
        },
        "restart_switch_in_heartbeats": dict(switch),
        "restart_switch_lines": [
            {"ts": utc_micro(m), "state": r.get("state"), "previous": r.get("previous")}
            for m, r in lifecycle.of_kind("restart_switch")
        ],
        "secrets_changed_lines": [
            {"ts": utc_micro(m), "roles": r.get("roles")}
            for m, r in lifecycle.of_kind("secrets_changed")
        ],
    }


def local_report(
    heartbeats: Sequence[Mapping[str, Any]],
    dependency: Sequence[Mapping[str, Any]],
    state_changes: Sequence[Mapping[str, Any]],
    since: datetime,
    until: datetime,
) -> dict[str, Any]:
    """T-ROUTE-21: a local_model status in the heartbeats at least every 5 minutes, every
    change of state with a line, and the periods the local model was unavailable."""
    beats: list[tuple[datetime, str]] = []
    for moment, record in _timed(heartbeats):
        deps = record.get("dependencies")
        status = deps.get(LOCAL_DEPENDENCY) if isinstance(deps, dict) else None
        if isinstance(status, str):
            beats.append((moment, status))
    points = [since, *(m for m, _ in beats), until]
    widest = max(
        ((b - a).total_seconds() for a, b in zip(points, points[1:], strict=False)), default=0.0
    )
    lines = [m for m, r in _timed(dependency) if _text(r, "dependency") == LOCAL_DEPENDENCY]
    router = [(m, r) for m, r in _timed(state_changes) if _text(r, "event") == "local_availability"]
    transitions: list[dict[str, Any]] = []
    unlogged: list[dict[str, Any]] = []
    for (before, old), (after, new) in zip(beats, beats[1:], strict=False):
        if old == new:
            continue
        failure_change = (old not in LOCAL_OK) or (new not in LOCAL_OK)
        logged = any(
            before - CHANGE_LINE_WINDOW <= m <= after + CHANGE_LINE_WINDOW for m in lines
        ) or any(before - CHANGE_LINE_WINDOW <= m <= after + CHANGE_LINE_WINDOW for m, _ in router)
        item = {
            "between_utc": [utc_micro(before), utc_micro(after)],
            "from": old,
            "to": new,
            "line": logged,
        }
        transitions.append(item)
        if failure_change and not logged:
            unlogged.append(item)
    periods: list[dict[str, Any]] = []
    current: list[tuple[datetime, str]] = []
    for moment, status in [*beats, (until, "ok")]:
        if status not in LOCAL_OK:
            current.append((moment, status))
            continue
        if current:
            periods.append(
                {
                    "from_utc": utc_micro(current[0][0]),
                    "to_utc": utc_micro(current[-1][0]),
                    "heartbeats": len(current),
                    "statuses": sorted({s for _, s in current}),
                }
            )
            current = []
    limit = LOCAL_RECORD_EVERY.total_seconds()
    verdict = NOT_SHOWN if not beats else PASS if widest <= limit and not unlogged else FAIL
    return {
        "verdict": verdict,
        "heartbeats_with_local_status": len(beats),
        "widest_interval_seconds": round(widest, 1),
        "limit_seconds": limit,
        "statuses": dict(Counter(s for _, s in beats)),
        "transitions": transitions[:100],
        "failure_transitions_without_a_line": unlogged,
        "unavailable_periods": periods,
        "router_local_availability_lines": [
            {"ts": utc_micro(m), "available": r.get("available"), "cause": r.get("cause")}
            for m, r in router
        ][:100],
        "dependency_state_lines_for_local_model": len(lines),
    }


def skill_of(tool: str) -> str:
    for skill, names in SKILL_TOOLS.items():
        for name in names:
            if tool == name or (name.endswith("_") and tool.startswith(name)):
                return skill
    return ""


def skills_report(turns: Sequence[Mapping[str, Any]], partial: bool) -> dict[str, Any]:
    """T-SKILL-05: tool uses per skill in the window's turns. The ledger keeps the distinct
    tool names of a turn, so a count is a lower bound of the invocations."""
    uses: Counter[str] = Counter()
    turn_count: Counter[str] = Counter()
    tools: dict[str, Counter[str]] = defaultdict(Counter)
    for record in turns:
        names = record.get("tools")
        seen: set[str] = set()
        for tool in names if isinstance(names, list) else []:
            if not isinstance(tool, str):
                continue
            skill = skill_of(tool)
            if not skill:
                continue
            uses[skill] += 1
            tools[skill][tool] += 1
            seen.add(skill)
        for skill in seen:
            turn_count[skill] += 1
    per_skill = {
        skill: {
            "tool_uses_lower_bound": uses[skill],
            "turns": turn_count[skill],
            "tools": dict(tools[skill]),
            "required": 2 if skill == CUSTOM_SKILL else 1,
        }
        for skill in SKILL_TOOLS
    }
    met = all(uses[skill] >= (2 if skill == CUSTOM_SKILL else 1) for skill in SKILL_TOOLS)
    return {
        "verdict": PASS if met else OPEN if partial else FAIL,
        "rule": "each of the 5 skills at least 1 tool use in the window, the custom skill "
        f"({CUSTOM_SKILL}) at least 2",
        "turns_in_window": len(turns),
        "skills": per_skill,
    }


def normal_use_report(
    turns: Sequence[Mapping[str, Any]], start: datetime, until: datetime
) -> dict[str, Any]:
    days: list[dict[str, Any]] = []
    verdicts: list[str] = []
    for index in range(2):
        low = start + timedelta(days=index)
        high = low + timedelta(days=1)
        counts = Counter(
            _text(record, "channel") if _text(record, "channel") in CHANNELS else "other"
            for moment, record in _timed(turns)
            if low <= moment < high
        )
        complete = until >= high
        met = (
            all(counts[channel] >= TURNS_PER_CHANNEL for channel in CHANNELS)
            and sum(counts[channel] for channel in CHANNELS) >= TURNS_PER_DAY
        )
        verdict = PASS if met else FAIL if complete else OPEN
        verdicts.append(verdict)
        days.append(
            {
                "day": index + 1,
                "from_utc": utc_text(low),
                "to_utc": utc_text(high),
                "complete_in_export": complete,
                "telegram": counts["telegram"],
                "web_ui": counts["web_ui"],
                "other": counts["other"],
                "verdict": verdict,
            }
        )
    verdict = FAIL if FAIL in verdicts else OPEN if OPEN in verdicts else PASS
    return {
        "verdict": verdict,
        "rule": f"each 24-hour window day at least {TURNS_PER_DAY} user turns, at least "
        f"{TURNS_PER_CHANNEL} through Telegram and {TURNS_PER_CHANNEL} through the web UI",
        "days": days,
    }


def incident_report(
    data: ExportData,
    lifecycle: Lifecycle,
    restarts: Sequence[Mapping[str, Any]],
    gaps: Sequence[RestartGap],
    over_limit: Sequence[Mapping[str, Any]],
    local_periods: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    platform = _timed(data.records[F_PLATFORM])
    pauses: list[tuple[datetime, datetime | None]] = []
    for moment, record in platform:
        if MAINTENANCE_PAUSE in _text(record, "text"):
            resume = next(
                (m for m, r in platform if m > moment and MAINTENANCE_RESUME in _text(r, "text")),
                None,
            )
            pauses.append((moment, resume))
            items.append(
                {
                    "kind": "maintenance_pause",
                    "start_utc": utc_micro(moment),
                    "end_utc": utc_micro(resume) if resume else None,
                    "seconds": round((resume - moment).total_seconds(), 1) if resume else None,
                    "what": "Cloud Run task paused and resumed for scheduled maintenance "
                    "(platform system log)",
                    "void": False,
                }
            )
    for restart in restarts:
        if restart["kind"] != "planned_restart":
            items.append(
                {
                    "kind": restart["kind"],
                    "start_utc": restart["shutdown_begin_utc"],
                    "end_utc": restart["boot_complete_utc"],
                    "seconds": restart["down_seconds"],
                    "what": f"shutdown ({restart['reason']}, signal {restart['signal']}) without a "
                    "planned_restart line; recovered by the platform",
                    "heartbeat_gap_seconds": restart["heartbeat_gap_seconds"],
                    "void": False,
                }
            )
    inside = 0
    for moment, record in _timed(data.records[F_REQUESTS]):
        if _text(record, "path") != HEALTH_PATH:
            continue
        if any(gap.holds(moment) for gap in gaps):
            inside += 1
            continue
        pause = next(
            (
                index
                for index, (begin, resume) in enumerate(pauses)
                if begin <= moment <= (resume or begin) + PAUSE_SLACK
            ),
            None,
        )
        items.append(
            {
                "kind": "probe_non_2xx_outside_restart_gaps",
                "start_utc": utc_micro(moment),
                "status": record.get("status"),
                "client": _text(record, "userAgentFamily") or None,
                "during_maintenance_pause": pause is not None,
                "void": False,
            }
        )
    for gap in over_limit:
        items.append(
            {
                "kind": "heartbeat_gap_over_limit",
                "start_utc": gap["from_utc"],
                "end_utc": gap["to_utc"],
                "seconds": gap["seconds"],
                "limit": gap["limit"],
                "source": gap.get("source"),
                "void": True,
            }
        )
    for record in data.records[F_AUDIT]:
        if record.get("principalPresent") is True:
            items.append(
                {
                    "kind": "operator_action",
                    "start_utc": _text(record, "ts"),
                    "methodName": _text(record, "methodName"),
                    "void": True,
                }
            )
    shutdown_spans: dict[str, tuple[datetime, datetime]] = {}
    for boot in lifecycle.by_boot:
        begin = lifecycle.first(boot, "shutdown_begin")
        end = lifecycle.first(boot, "shutdown_complete")
        if begin:
            shutdown_spans[boot] = (begin[0], end[0] if end else begin[0] + timedelta(minutes=2))
    for moment, record in lifecycle.of_kind("child_stopped"):
        span = shutdown_spans.get(_text(record, "bootId"))
        if span and span[0] <= moment <= span[1]:
            continue
        items.append(
            {
                "kind": "child_exit_outside_shutdown",
                "start_utc": utc_micro(moment),
                "child": record.get("child"),
                "exit_status": record.get("exitStatus"),
                "void": False,
            }
        )
    for kind in ("supervisor_crashed", "boot_error"):
        for moment, _record in lifecycle.of_kind(kind):
            items.append({"kind": kind, "start_utc": utc_micro(moment), "void": False})
    for period in local_periods:
        items.append(
            {
                "kind": "local_model_unavailable",
                "start_utc": period["from_utc"],
                "end_utc": period["to_utc"],
                "void": False,
            }
        )
    items.sort(key=lambda item: str(item.get("start_utc")))
    for number, item in enumerate(items, start=1):
        item["id"] = number
        item["timezone"] = "UTC"
    other = Counter(
        f"{_text(r, 'path') or '?'} {r.get('status')}"
        for r in data.records[F_REQUESTS]
        if _text(r, "path") != HEALTH_PATH
    )
    return {
        "verdict": FAIL if any(item["void"] for item in items) else PASS,
        "rule": "incidents are listed with UTC times; only a gap over its limit and an operator "
        "action are void conditions here (a platform-managed restart with automatic recovery "
        "is an incident, not a void condition)",
        "count": len(items),
        "items": items,
        "probe_non_2xx_inside_restart_gaps": inside,
        "other_non_2xx_requests": dict(other.most_common()),
    }


def export_report(
    data: ExportData, recorded_start: datetime, end_record: datetime | None
) -> dict[str, Any]:
    """T-MEM-12: the export used the recorded bounds, started within 60 minutes after the
    end, holds the 6 kinds and passed the sanitizer."""
    kinds = data.summary.get("kinds_present")
    kinds = kinds if isinstance(kinds, dict) else {}
    present = kinds.get("present") == kinds.get("of") == 6
    sanitizer = data.summary.get("sanitizer")
    sanitizer = sanitizer if isinstance(sanitizer, dict) else {}
    clean = sanitizer.get("secret_shape_findings") == 0 and sanitizer.get("identifiers_left") == 0
    since_ok = data.since == recorded_start
    until_ok = end_record is not None and data.until == end_record
    started_ok: bool | None = None
    if end_record is not None and data.started is not None:
        started_ok = timedelta(0) <= data.started - end_record <= EXPORT_DEADLINE
    complete = data.summary.get("complete") is True
    if (
        not (present and clean and since_ok and complete)
        or started_ok is False
        or (end_record is not None and not until_ok)
    ):
        verdict = FAIL
    elif end_record is None:
        verdict = NOT_SHOWN
    else:
        verdict = PASS
    return {
        "verdict": verdict,
        "since_equals_recorded_start": since_ok,
        "until_equals_recorded_end": until_ok if end_record is not None else None,
        "started_within_60_minutes_after_end": started_ok,
        "kinds_present": kinds,
        "all_six_kinds_present": present,
        "sanitizer_clean": clean,
        "all_sources_read": complete,
        "source_errors": data.summary.get("source_errors"),
    }


# --- reconcile -----------------------------------------------------------------------------


def reconcile_command(
    root: Path,
    export_text: str,
    planned_limit: float,
    normal_limit: float,
    evidence_text: str,
    clock: Callable[[], datetime] = now_utc,
) -> int:
    for name, value in (("--planned-limit", planned_limit), ("--normal-limit", normal_limit)):
        if not 0 < value <= 600:
            raise UsageError(f"{name} must be above 0 and at most 600 seconds")
    reconciled = clock()
    data = load_export(root, export_text)
    evidence_dir = place(root, evidence_text, (EVIDENCE_DIR, ARTIFACTS))
    recorded_start = window_start(root)
    ends = end_records(root)
    end_record: datetime | None = None
    if ends:
        record = json.loads(ends[0].read_text(encoding="utf-8"))
        window = record.get("window") if isinstance(record, dict) else None
        end_record = parse_time(window.get("end_utc")) if isinstance(window, dict) else None
    defs = job_definitions()
    since, until = data.since, data.until
    partial = (until - since) < WINDOW

    lifecycle = Lifecycle(data.records[F_LIFECYCLE])
    planned = [Beat(m, _text(r, "bootId")) for m, r in lifecycle.of_kind("planned_restart")]
    log_beats = [Beat(m, _text(r, "bootId")) for m, r in _timed(data.records[F_HEARTBEAT])]
    object_beats = [
        Beat(m, _text(r, "bootId")) for m, r in _timed(data.records[F_BUCKET_HEARTBEAT])
    ]
    log_gaps = heartbeat_gaps(log_beats, since, until, planned, planned_limit, normal_limit)
    object_gaps = heartbeat_gaps(object_beats, since, until, planned, planned_limit, normal_limit)
    log_gap_report = gap_report(log_gaps, len(log_beats))
    object_gap_report = gap_report(object_gaps, len(object_beats))
    # A source without heartbeats is judged only when the export read every source: then
    # its one gap over the whole window is real; otherwise it could not be shown.
    complete = data.summary.get("complete") is True
    judged = [
        (source, report)
        for source, report, beats in (
            ("log_lines", log_gap_report, log_beats),
            ("bucket_objects", object_gap_report, object_beats),
        )
        if beats or complete
    ]
    over = [{**gap, "source": source} for source, report in judged for gap in report["over_limit"]]
    gaps_verdict = FAIL if over else NOT_SHOWN if len(judged) < 2 else PASS

    gaps = restart_gaps(log_beats, lifecycle, planned)
    restarts = restart_list(lifecycle, gaps, since, until)
    runs = job_runs(data.records[F_JOB])
    snapshot = next(
        (r for r in data.records[F_BUCKET_SNAPSHOTS] if r.get("kind") == "manifest"), None
    )
    ledger = Ledger.of(
        data.records[F_DELIVERIES], _time(snapshot, "created_utc") if snapshot else None
    )
    markers = data.records[F_BUCKET_MARKERS]
    window_runs = [run for run in runs if since <= run.finished <= until]
    briefing = daily_report(
        defs.briefing_job, defs.briefing, defs, window_runs, ledger, markers, since, until
    )
    recap = daily_report(
        defs.recap_job, defs.recap, defs, window_runs, ledger, markers, since, until
    )
    watcher = watcher_report(defs, window_runs, gaps, since, until)
    pairing = pairing_report(window_runs, ledger, since, until)
    duplicates = duplicate_report(ledger, defs.zone, since, until)
    deployed = sorted(
        {
            (str(job.get("name")), str(job.get("schedule")), str(job.get("timezone")))
            for _, line in lifecycle.of_kind("jobs_registered")
            for job in _list(line.get("jobs"))
            if isinstance(job, dict)
        }
    )
    wanted = {
        (defs.briefing_job, f"{defs.briefing.minute} {defs.briefing.hour} * * *", defs.zone_name),
        (defs.recap_job, f"{defs.recap.minute} {defs.recap.hour} * * *", defs.zone_name),
        (defs.watcher_job, defs.watcher_schedule, defs.zone_name),
    }
    job_verdicts = [
        briefing["verdict"],
        recap["verdict"],
        watcher["verdict"],
        pairing["verdict"],
        duplicates["verdict"],
    ]
    jobs_verdict = FAIL if FAIL in job_verdicts else OPEN if OPEN in job_verdicts else PASS
    turns = [
        r for r in data.records[F_ACTIVITY] if r.get("kind") == "turn" and _within(r, since, until)
    ]
    local = local_report(
        data.records[F_HEARTBEAT],
        data.records[F_DEPENDENCY],
        data.records[F_STATE_CHANGE],
        since,
        until,
    )
    incidents = incident_report(data, lifecycle, restarts, gaps, over, local["unavailable_periods"])
    end = end_record if end_record is not None else until
    length_seconds = (end - recorded_start).total_seconds()
    rules: dict[str, Any] = {
        "window_length": {
            "verdict": PASS if length_seconds >= WINDOW.total_seconds() else FAIL,
            "start_utc": utc_text(recorded_start),
            "end_utc": utc_text(end),
            "end_source": relative_name(root, ends[0])
            if ends
            else "the export's --until (no end record yet)",
            "seconds": int(length_seconds),
            "length": duration_text(length_seconds),
            "required_seconds": int(WINDOW.total_seconds()),
            "end_records": [relative_name(root, path) for path in ends],
        },
        "heartbeat_gaps": {
            "verdict": gaps_verdict,
            "limits": {
                "planned_restart_slot_seconds": planned_limit,
                "normal_seconds": normal_limit,
            },
            "expected_heartbeats_at_60_s": int((until - since).total_seconds() // 60),
            "log_lines": log_gap_report,
            "bucket_objects": object_gap_report,
            "planned_restart_lines": len(planned),
        },
        "production_unchanged": production_report(
            data.records[F_HEARTBEAT], data.records[F_AUDIT], lifecycle, freeze_facts(root)
        ),
        "jobs": {
            "verdict": jobs_verdict,
            "definitions": {
                "source": "src/a3_state/registration.py",
                "timezone": defs.zone_name,
                "briefing_local": defs.briefing.strftime("%H:%M"),
                "recap_local": defs.recap.strftime("%H:%M"),
                "watcher_schedule": defs.watcher_schedule,
                "daily_grace_minutes": int(defs.grace.total_seconds() // 60),
                "deployed_jobs_registered": [
                    {"name": name, "schedule": schedule, "timezone": zone}
                    for name, schedule, zone in deployed
                ],
                "deployed_matches_definitions": set(deployed) == wanted if deployed else None,
            },
            "briefing": briefing,
            "recap": recap,
            "watcher": watcher,
            "delivery_pairing": pairing,
            "duplicate_deliveries": duplicates,
        },
        "incidents": incidents,
        "local_reachability": local,
        "skills": skills_report(turns, partial),
        "normal_use": normal_use_report(turns, recorded_start, until),
        "export": export_report(data, recorded_start, end_record),
    }
    verdicts = {name: str(rule["verdict"]) for name, rule in rules.items()}
    void_rules = ("window_length", "heartbeat_gaps", "production_unchanged", "jobs", "incidents")
    report: dict[str, Any] = {
        "schema": "a3-m9-window-reconciliation-v1",
        "title": "Reconciliation of the 48-hour window export against TEST_PLAN Section 13",
        "tool": f"{TOOL} reconcile",
        "reconciled_utc": utc_text(reconciled),
        "export": {
            "dir": data.directory,
            "summary_sha256": data.summary_sha256,
            "files_verified_against_summary": True,
            "since_utc": utc_text(since),
            "until_utc": utc_text(until),
            "started_utc": utc_text(data.started) if data.started else None,
            "partial_window": partial,
        },
        "verdicts": verdicts,
        "window_void_conditions_seen": [name for name in void_rules if verdicts[name] == FAIL],
        "rules": rules,
        "restarts": restarts,
        "boots_in_order": list(
            dict.fromkeys(beat.boot for beat in sorted(log_beats, key=lambda b: b.ts))
        ),
    }
    text = dumps_document(report)
    problems = output_problems("reconciliation", text, [])
    if problems:
        for problem in problems:
            print(f"refused to write: {problem}", file=sys.stderr)
        return EXIT_FAILED
    path = evidence_dir / f"{RECONCILE_PREFIX}{stamp_of(reconciled)}.json"
    if path.exists():
        raise Refused("the reconciliation file exists already")
    write_new(path, text)
    print(relative_name(root, path))
    for name, verdict in verdicts.items():
        print(f"  {name}: {verdict}")
    if FAIL in verdicts.values():
        return EXIT_FALSE
    if OPEN in verdicts.values() or NOT_SHOWN in verdicts.values():
        return EXIT_OPEN
    return EXIT_OK


# --- command line --------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(__doc__ or "").split("\n\n", 1)[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="action", required=True)
    end = sub.add_parser("end", help="Record the window end once, at the moment (48 h minimum).")
    end.add_argument("--dry-run", action="store_true", help="Print the record; write nothing.")
    export = sub.add_parser("export", help="Read-only export of the window evidence.")
    export.add_argument("--since", required=True, help="Window start, e.g. 2026-11-15T09:20:57Z.")
    export.add_argument("--until", required=True, help="Window end (the recorded end).")
    export.add_argument("--out", help="Export directory under .artifacts (default: a new one).")
    export.add_argument("--evidence-dir", default=EVIDENCE_DIR, help="Where the summary goes.")
    reconcile = sub.add_parser("reconcile", help="Reconcile an export against Section 13.")
    reconcile.add_argument("--export", required=True, dest="export_dir")
    reconcile.add_argument("--planned-limit", type=float, default=177.0)
    reconcile.add_argument("--normal-limit", type=float, default=180.0)
    reconcile.add_argument("--evidence-dir", default=EVIDENCE_DIR)
    args = parser.parse_args(argv)
    try:
        if args.action == "end":
            return end_command(ROOT, read_clock(), dry_run=args.dry_run)
        if args.action == "export":
            return export_command(
                ROOT,
                args.since,
                args.until,
                args.out,
                args.evidence_dir,
                os.environ,
                system_runner,
                operator=_login(),
            )
        return reconcile_command(
            ROOT, args.export_dir, args.planned_limit, args.normal_limit, args.evidence_dir
        )
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return EXIT_REFUSED
    except UsageError as error:
        print(f"usage: {error}", file=sys.stderr)
        return EXIT_USAGE
    except SourceError as error:
        # Built by this tool from masked gcloud output; it holds no identifier.
        print(f"failed: {error}", file=sys.stderr)
        return EXIT_FAILED
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"failed: {type(error).__name__}", file=sys.stderr)
        return EXIT_FAILED


def _login() -> str:
    """The operator's login, masked in every output like the project id; "" if unknown."""
    try:
        return getpass.getuser()
    except (OSError, KeyError):
        return ""


if __name__ == "__main__":
    raise SystemExit(main())
