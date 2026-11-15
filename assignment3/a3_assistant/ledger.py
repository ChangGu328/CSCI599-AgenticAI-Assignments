"""Append-only ledgers of the proactive features: what was delivered and what was done.

Two streams, each one JSON object per line in one file per local day,
``<data>/ledger/<stream>-YYYY-MM-DD.jsonl``. ``<data>`` is ``A3_PROACTIVE_DATA_DIR`` or
``$HERMES_HOME/plugin-data/a3_assistant`` (in the snapshot set of the state sync), and the day
is the local date (A3_TIMEZONE) of the record's ``ts``.

- ``deliveries``: every briefing, recap, alert and detected new event with the text handed to
  Telegram, its trigger and trigger time, and, as later records, the delivery outcomes that
  name them by id (T-PRO-10). A briefing, recap or alert sent again after an explicitly
  failed delivery is a new record of the same kind whose ``retry_of`` names the first one.
  ``ledger_tools`` reads them back for a grader without Telegram.
- ``activity``: one record per user turn and per proactive job run, plus drafts created, send
  approvals requested and seeds planted. It holds no message text: an activity record that
  carries ``text`` is refused, and its only free field is a label of at most 40 characters
  that must consist of task category names (``TASK_CATEGORIES``), so it cannot carry a
  sentence either (T-PRO-02, T-PRO-06, T-PRO-10).

Records are never rewritten (T-PRO-10 "append-only"): a later fact, such as a delivery
outcome, is a new record. Every record has ``v`` (1), ``ts`` (UTC, ``YYYY-MM-DDTHH:MM:SSZ``),
``kind`` and ``id`` (16 random hex digits) and exactly the fields of its kind (``SCHEMAS``).
The fields are checked when a record is written and again when it is read, because a file may
come from a restored snapshot or a manual edit: unknown fields are dropped, text is freed of
control and invisible characters and cut to its limit, an unusable optional field gets its
default, and a record whose required field is unusable is refused on write and skipped on
read. A missing or zone-less ``trigger_time`` does not cost the record: the record's own time
is stored in its place and the problem is logged (degrade and report), so the text of a
delivery is never lost to a bad time stamp.

The write discipline is adapted from ``a3_memory/sources.py``: the in-process lock and an
exclusive ``fcntl`` lock on a ``.lock`` sidecar of the stream, then one ``os.write`` of one
whole line on an ``O_APPEND | O_NOFOLLOW | O_CREAT`` descriptor of a regular file, then
fsync. Files are 0600 and the ledger directory 0700. A trailing line torn by a crash is closed
before the next record, and readers skip torn or invalid lines. Readers open day files without
following a symbolic link and read regular files only, so a special file in the ledger
directory cannot block a read.

``append`` never raises: it returns the stored record, or None when the record was refused or
could not be written, and logs which (never a value). Reads treat a missing file as an empty
day and count a file they cannot read in ``Ledger.read_failures``. Standard library only.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import stat
import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

from . import untrusted
from .calendar_tools import DEFAULT_TIMEZONE, TIMEZONE_ENV
from .proactive_types import DELIVERY_CHANNEL, PROACTIVE_JOBS, TRIGGERS

try:  # POSIX only; without it the in-process lock below still serialises one process.
    import fcntl
except ImportError:  # pragma: no cover - not reachable on the supported platforms
    fcntl = None  # type: ignore[assignment]

DATA_DIR_ENV = "A3_PROACTIVE_DATA_DIR"
HERMES_HOME_ENV = "HERMES_HOME"
PLUGIN_DATA = Path("plugin-data") / "a3_assistant"
LEDGER_DIR = "ledger"
FILE_SUFFIX = ".jsonl"
LOCK_SUFFIX = ".lock"
FILE_MODE = 0o600
DIRECTORY_MODE = 0o700
SCHEMA_VERSION = 1
COMMON_FIELDS: tuple[str, ...] = ("v", "ts", "kind", "id")
# A day file takes no record once it holds this many bytes. No record line is longer than
# MAX_LINE_BYTES, so a reader that reads both limits together never cuts a written line.
MAX_DAY_FILE_BYTES = 8 * 1024 * 1024
MAX_LINE_BYTES = 64 * 1024

STREAM_ACTIVITY = "activity"
STREAM_DELIVERIES = "deliveries"
STREAMS: tuple[str, ...] = (STREAM_ACTIVITY, STREAM_DELIVERIES)

KIND_BRIEFING = "briefing"
KIND_RECAP = "recap"
KIND_ALERT = "alert"
KIND_NEW_EVENT = "new_event"
KIND_DELIVERY = "delivery"
KIND_TURN = "turn"
KIND_JOB_RUN = "job_run"
KIND_DRAFT_CREATED = "draft_created"
KIND_APPROVAL_REQUESTED = "approval_requested"
KIND_SEED_PLANTED = "seed_planted"
# The kinds whose text was handed to Hermes for delivery; a delivery outcome is owed for them,
# and an explicitly failed one is sent again.
DELIVERED_KINDS: tuple[str, ...] = (KIND_BRIEFING, KIND_RECAP, KIND_ALERT)
# The kinds whose delivery outcome is read from Hermes and recorded: the delivered kinds and
# the new events that a watcher message lists (T-PRO-10: delivery time and outcome). A new
# event is never sent again; only the outcome of its message is recorded.
SETTLED_KINDS: tuple[str, ...] = (*DELIVERED_KINDS, KIND_NEW_EVENT)

# Field limits.
TEXT_MAX_CHARS = 4000
TITLE_MAX_CHARS = 300
EVENT_KEY_MAX_CHARS = 200
ERROR_MAX_CHARS = 200
LABEL_MAX_CHARS = 40
MAX_TOOLS = 20
MAX_REFS = 100
MAX_COUNT = 1_000_000
MAX_TIME_TEXT = 64

# Values of the enumerated fields.
ALERT_KINDS: tuple[str, ...] = (
    "meeting",
    "catch_up",
    "urgent_mail",
    "unanswered_mail",
    "deadline",
    "watcher_notice",
    "retry",
)
OUTCOME_DELIVERED = "delivered"
OUTCOME_UNKNOWN = "unknown"
OUTCOME_QUEUED = "queued"
DELIVERY_OUTCOMES: tuple[str, ...] = (
    OUTCOME_DELIVERED,
    "failed",
    "suppressed",
    OUTCOME_UNKNOWN,
    OUTCOME_QUEUED,
    "not_configured",
)
# Outcomes that Hermes never changes again. "queued" is not one: the send still waits in the
# Hermes delivery queue, which later settles it as delivered, failed, suppressed or unknown
# (cron/delivery_outcome.py in Hermes v0.22.7). A record whose newest outcome is "queued" is
# therefore still pending, so its final outcome is read and recorded later.
FINAL_OUTCOMES: frozenset[str] = frozenset(DELIVERY_OUTCOMES) - {OUTCOME_QUEUED}
CHANNEL_WEB_UI = "web_ui"
CHANNEL_TELEGRAM = "telegram"
CHANNEL_CLI = "cli"
CHANNEL_API = "api"
CHANNEL_UNKNOWN = "unknown"
CHANNELS: tuple[str, ...] = (
    CHANNEL_WEB_UI,
    CHANNEL_TELEGRAM,
    CHANNEL_CLI,
    CHANNEL_API,
    CHANNEL_UNKNOWN,
)
ROUTE_LOCAL = "local"
ROUTE_CLOUD = "cloud"
ROUTE_UNKNOWN = "unknown"
ROUTES: tuple[str, ...] = (ROUTE_LOCAL, ROUTE_CLOUD, ROUTE_UNKNOWN)
TURN_OK = "ok"
TURN_ERROR = "error"
TURN_HELD = "held"
TURN_OUTCOMES: tuple[str, ...] = (TURN_OK, TURN_ERROR, TURN_HELD)
JOB_OUTCOMES: tuple[str, ...] = ("delivered", "silent", "skipped", "error")
JOB_SOURCE = "cron"
# How Hermes started a run-now (``activity.cron_trigger``): "api_jobs_run" is a run that
# Hermes ``trigger_job`` queued for the next tick, which the operator endpoint and the Hermes
# command line both do; "direct" is a run Hermes started outside the tick.
OPERATOR_PATH_API = "api_jobs_run"
OPERATOR_PATH_DIRECT = "direct"
OPERATOR_PATH_NONE = ""
OPERATOR_PATHS: tuple[str, ...] = (OPERATOR_PATH_API, OPERATOR_PATH_DIRECT, OPERATOR_PATH_NONE)
SEED_TARGETS: tuple[str, ...] = ("calendar", "mail")
# The words a task label is built from (``activity.make_label``): the categories of the tools
# a turn ran, in this order, or "conversation" when it ran none.
TASK_CATEGORIES: tuple[str, ...] = (
    "calendar",
    "inbox",
    "email draft",
    "send request",
    "web search",
    "weather",
    "deadlines",
    "memory",
    "ledger lookup",
    "meeting prep",
    "scheduling",
    "other",
)
LABEL_CONVERSATION = "conversation"

_RECORD_ID_RE = re.compile(r"[0-9a-f]{16}")
_SESSION_RE = re.compile(r"[0-9a-f]{16}")
TOOL_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_EXECUTION_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_MARKER_RE = re.compile(r"[a-z0-9_-]{1,32}")
# Category names joined by ", ", then " +N more" when the label left categories out.
_LABEL_RE = re.compile(r"(?P<parts>[a-z][a-z ,]*?)(?: \+(?P<more>[1-9][0-9]?) more)?")
_STORED_TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_DAY_FILE_RE = re.compile(r"(?P<stream>[a-z]+)-(?P<day>\d{4}-\d{2}-\d{2})\.jsonl")
# What a field check raises for a value it cannot use.
_UNUSABLE = (ValueError, TypeError, OverflowError)

_logger = logging.getLogger("a3_assistant.ledger")
_process_lock = threading.Lock()
_reported_lock = threading.Lock()
_reported: set[tuple[str, str]] = set()


# --- Stored times -------------------------------------------------------------------------


def utc_text(value: object) -> str:
    """``value`` in the stored form ``YYYY-MM-DDTHH:MM:SSZ``, cut to whole seconds.

    Takes an aware datetime or an ISO 8601 text with a zone. Anything else, a time without a
    zone included (its instant is unknown), raises ValueError or TypeError.
    """
    if isinstance(value, str) and len(value) <= MAX_TIME_TEXT:
        value = datetime.fromisoformat(value.strip())
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise TypeError("not a time with a zone")
    return value.astimezone(UTC).replace(tzinfo=None, microsecond=0).isoformat() + "Z"


def parse_utc(value: object) -> datetime | None:
    """The instant of a stored time text, or None when ``value`` is not one."""
    if not isinstance(value, str) or not _STORED_TIME_RE.fullmatch(value):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _as_utc(moment: datetime) -> datetime:
    """An aware UTC instant; a naive value is taken as UTC.

    An instant whose UTC form lies just outside the calendar (an offset applied to the first
    or last representable day) is held at that end, so a wide range never raises.
    """
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    try:
        return moment.astimezone(UTC)
    except OverflowError:
        return (datetime.min if moment.year == 1 else datetime.max).replace(tzinfo=UTC)


def _shifted_day(moment: datetime, tz: tzinfo, days: int) -> date:
    """The local date of ``moment`` moved by ``days``, held inside the calendar."""
    try:
        return moment.astimezone(tz).date() + timedelta(days=days)
    except OverflowError:
        return date.min if days < 0 else date.max


def _system_now() -> datetime:
    return datetime.now(UTC)


# --- Field rules --------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldRule:
    """How one field of a kind is checked.

    ``check`` returns the value to store and raises ValueError, TypeError or OverflowError
    for a value it cannot use. Such a value is replaced by ``default``, or by the record's
    own ``ts`` when ``record_time_default`` is set, unless the field is ``required``: then
    the whole record is unusable.
    """

    check: Callable[[object], object]
    default: object = None
    required: bool = False
    record_time_default: bool = False


def _clean(value: object, limit: int, *, multiline: bool) -> str:
    """Text without control or invisible characters, cut to ``limit`` characters.

    Multi-line text keeps its line breaks; any other text becomes one line with single spaces.
    """
    if not isinstance(value, str):
        raise TypeError("not text")
    cleaned = untrusted.clean_text(value)[0]
    if multiline:
        return cleaned.replace("\r\n", "\n").replace("\r", "\n")[:limit]
    return " ".join(cleaned.split())[:limit].rstrip()


def _text_rule(limit: int, *, multiline: bool = False) -> FieldRule:
    def check(value: object) -> str:
        return _clean(value, limit, multiline=multiline)

    return FieldRule(check, default="")


def _choice_rule(choices: Collection[str], *, default: str | None = None) -> FieldRule:
    """One of ``choices``; without a default the field is required."""

    def check(value: object) -> str:
        if isinstance(value, str) and value in choices:
            return value
        raise ValueError("not an allowed value")

    return FieldRule(check, default=default, required=default is None)


def _pattern_rule(pattern: re.Pattern[str]) -> FieldRule:
    def check(value: object) -> str:
        if isinstance(value, str) and pattern.fullmatch(value):
            return value
        raise ValueError("not in the expected form")

    return FieldRule(check, default="")


def _time_rule() -> FieldRule:
    """A UTC time stamp, or None when there is none."""
    return FieldRule(utc_text, default=None)


def _trigger_time_rule() -> FieldRule:
    """The trigger time (T-PRO-10): a time stamp that every handed-over record carries. An
    unusable value is replaced by the record's own time rather than costing the record."""
    return FieldRule(utc_text, record_time_default=True)


def _check_flag(value: object) -> bool:
    if isinstance(value, bool):
        return value
    raise TypeError("not a flag")


def _check_count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("not a count")
    return max(0, min(MAX_COUNT, value))


def _check_label(value: object) -> str:
    """A task label: "conversation", or distinct names of ``TASK_CATEGORIES`` joined by
    ", ", followed by " +N more" when categories were left out; at most 40 characters.

    Any other text, such as a sentence or a name, is unusable, so that a label can never
    carry message text (T-PRO-10), not even from a hand-edited or restored day file.
    """
    if not isinstance(value, str):
        raise TypeError("not text")
    label = value.strip()
    match = _LABEL_RE.fullmatch(label)
    if match is None or len(label) > LABEL_MAX_CHARS:
        raise ValueError("not a label")
    if label == LABEL_CONVERSATION:
        return label
    parts = match.group("parts").split(", ")
    more = int(match.group("more") or 0)
    if (
        len(set(parts)) != len(parts)
        or not set(parts) <= set(TASK_CATEGORIES)
        or len(parts) + more > len(TASK_CATEGORIES)
    ):
        raise ValueError("not a label")
    return label


def _names_rule(pattern: re.Pattern[str], limit: int, *, required: bool = False) -> FieldRule:
    """A list of distinct names in the given form, at most ``limit``; others are dropped.

    The check fails only for an empty list in a required field, so an optional list needs no
    default: it is stored as a new, possibly empty, list.
    """

    def check(value: object) -> list[str]:
        items = value if isinstance(value, (list, tuple)) else ()
        usable = (item for item in items if isinstance(item, str) and pattern.fullmatch(item))
        names = list(dict.fromkeys(usable))[:limit]
        if required and not names:
            raise ValueError("an empty list")
        return names

    return FieldRule(check, required=required)


_RUN: dict[str, FieldRule] = {
    "job": _choice_rule(PROACTIVE_JOBS),
    "trigger": _choice_rule(TRIGGERS),
    "execution_id": _pattern_rule(_EXECUTION_ID_RE),
}
_EVENT: dict[str, FieldRule] = {
    "event_key": _text_rule(EVENT_KEY_MAX_CHARS),
    "title": _text_rule(TITLE_MAX_CHARS),
    "when": _time_rule(),
}
_HANDED_OVER: dict[str, FieldRule] = {
    **_RUN,
    "channel": _choice_rule((DELIVERY_CHANNEL,), default=DELIVERY_CHANNEL),
    "trigger_time": _trigger_time_rule(),
    "text": _text_rule(TEXT_MAX_CHARS, multiline=True),
    "marker": _pattern_rule(_MARKER_RE),
    "catch_up": FieldRule(_check_flag, default=False),
    # The id of the record whose failed delivery this one sends again (a retry of the
    # watcher); "" for a first delivery. ``briefing_history`` reads it.
    "retry_of": _pattern_rule(_RECORD_ID_RE),
    # The id of an earlier record of the same slot that a catch-up replaces: that attempt
    # wrote its record and then died before it handed the text over, so its text never left.
    # Readers count the catch-up and leave the replaced record out (``superseded_ids``).
    "supersedes": _pattern_rule(_RECORD_ID_RE),
}
# Whether the watcher message showed the item's line. A message keeps to 1,500 characters,
# so it may count some alerts or new events instead of showing them ("N alerts not shown
# here"); their record keeps the line they would have had, flagged False, and the ledger
# tools say that it was listed in the ledger only.
_SHOWN: dict[str, FieldRule] = {"shown": FieldRule(_check_flag, default=True)}
_SESSION: dict[str, FieldRule] = {
    "channel": _choice_rule(CHANNELS, default=CHANNEL_UNKNOWN),
    "session": _pattern_rule(_SESSION_RE),
}

# stream -> kind -> field -> rule. A record holds exactly the common fields and these.
SCHEMAS: Mapping[str, Mapping[str, Mapping[str, FieldRule]]] = {
    STREAM_DELIVERIES: {
        KIND_BRIEFING: _HANDED_OVER,
        KIND_RECAP: _HANDED_OVER,
        KIND_ALERT: {
            **_HANDED_OVER,
            "alert_kind": _choice_rule(ALERT_KINDS),
            **_EVENT,
            **_SHOWN,
        },
        KIND_NEW_EVENT: {
            **_RUN,
            "channel": _choice_rule((DELIVERY_CHANNEL,), default=DELIVERY_CHANNEL),
            "trigger_time": _trigger_time_rule(),
            **_EVENT,
            # The line of the watcher message that listed the new event.
            "text": _text_rule(TEXT_MAX_CHARS, multiline=True),
            **_SHOWN,
            "supersedes": _pattern_rule(_RECORD_ID_RE),
        },
        KIND_DELIVERY: {
            "refs": _names_rule(_RECORD_ID_RE, MAX_REFS, required=True),
            "execution_id": _pattern_rule(_EXECUTION_ID_RE),
            "outcome": _choice_rule(DELIVERY_OUTCOMES, default=OUTCOME_UNKNOWN),
            "delivery_time": _time_rule(),
            "error": _text_rule(ERROR_MAX_CHARS),
        },
    },
    STREAM_ACTIVITY: {
        KIND_TURN: {
            **_SESSION,
            "label": FieldRule(_check_label, default=""),
            "tools": _names_rule(TOOL_NAME_RE, MAX_TOOLS),
            "route": _choice_rule(ROUTES, default=ROUTE_UNKNOWN),
            "outcome": _choice_rule(TURN_OUTCOMES),
        },
        KIND_JOB_RUN: {
            **_RUN,
            "source": _choice_rule((JOB_SOURCE,), default=JOB_SOURCE),
            "operator_path": _choice_rule(OPERATOR_PATHS, default=OPERATOR_PATH_NONE),
            "outcome": _choice_rule(JOB_OUTCOMES),
            "items": FieldRule(_check_count, default=0),
        },
        KIND_DRAFT_CREATED: _SESSION,
        KIND_APPROVAL_REQUESTED: _SESSION,
        KIND_SEED_PLANTED: {
            "what": _choice_rule(SEED_TARGETS),
            "count": FieldRule(_check_count, default=0),
        },
    },
}
# kind -> its fields beyond the common ones, in the order they are stored.
KIND_FIELDS: Mapping[str, tuple[str, ...]] = {
    kind: tuple(rules) for kinds in SCHEMAS.values() for kind, rules in kinds.items()
}


# --- Settings -----------------------------------------------------------------------------


def _report_once(variable: str, value: str, problem: str) -> None:
    """Log a bad setting once per value; the value itself is never logged."""
    with _reported_lock:
        if (variable, value) in _reported:
            return
        _reported.add((variable, value))
    _logger.warning("%s: %s", variable, problem)


def _zone(name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        return None


def configured_zone(env: Mapping[str, str]) -> tzinfo:
    """The zone named by A3_TIMEZONE, else the profile default, else UTC (T-PRO-11).

    A name that is not a known zone is reported once and the default is used.
    """
    name = env.get(TIMEZONE_ENV, "").strip()
    if name:
        zone = _zone(name)
        if zone is not None:
            return zone
        _report_once(TIMEZONE_ENV, name, "not a known time zone; using the default zone")
    return _zone(DEFAULT_TIMEZONE) or UTC


def data_dir(env: Mapping[str, str]) -> Path | None:
    """Where the ledgers live: A3_PROACTIVE_DATA_DIR, else the plugin data directory.

    The plugin data directory is ``$HERMES_HOME/plugin-data/a3_assistant``, with the Hermes
    default home ``~/.hermes`` when HERMES_HOME is not set. An override that is not an
    absolute path is reported once and ignored. None when no home directory can be found.
    """
    override = env.get(DATA_DIR_ENV, "").strip()
    if override:
        if Path(override).is_absolute():
            return Path(override)
        _report_once(DATA_DIR_ENV, override, "not an absolute path; using the default directory")
    home = env.get(HERMES_HOME_ENV, "").strip()
    try:
        base = Path(home).expanduser().absolute() if home else Path.home() / ".hermes"
    except (RuntimeError, OSError):
        return None
    return base / PLUGIN_DATA


# --- Record access ------------------------------------------------------------------------


def text_of(record: Mapping[str, object], key: str) -> str:
    """The text stored under ``key``; "" when the field is absent or not text."""
    value = record.get(key)
    return value if isinstance(value, str) else ""


def strings_of(record: Mapping[str, object], key: str) -> list[str]:
    """The texts of the list stored under ``key``; [] when there is none."""
    value = record.get(key)
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def count_of(record: Mapping[str, object], key: str) -> int:
    """The count stored under ``key``; 0 when the field is absent or not a count."""
    value = record.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def superseded_ids(records: Iterable[Mapping[str, object]]) -> set[str]:
    """The ids of records that a catch-up record among ``records`` replaces (its
    ``supersedes`` field): their text never left, so readers leave them out."""
    return {ref for record in records if (ref := text_of(record, "supersedes"))}


def latest_outcomes(
    records: Iterable[Mapping[str, object]],
) -> dict[str, Mapping[str, object]]:
    """For each record id, the newest ``delivery`` record that names it.

    A final outcome is never replaced by a later ``queued`` one, the same rule by which
    ``Ledger.pending_deliveries`` settles a record, so the two never disagree.
    """
    found: dict[str, Mapping[str, object]] = {}
    for record in sorted(records, key=lambda item: text_of(item, "ts")):
        if record.get("kind") == KIND_DELIVERY:
            final = text_of(record, "outcome") in FINAL_OUTCOMES
            for ref in strings_of(record, "refs"):
                if final or text_of(found.get(ref, {}), "outcome") not in FINAL_OUTCOMES:
                    found[ref] = record
    return found


# --- Record checks and encoding -----------------------------------------------------------


def _kind_fields(
    stream: str,
    kind: object,
    data: Mapping[str, object],
    ts: str,
    replaced: list[str] | None = None,
) -> dict[str, object] | None:
    """The checked fields of ``kind`` in ``stream``, or None when the record is unusable.

    Unknown kinds are unusable, and so is an activity record that carries ``text``: the
    activity stream never holds message text (T-PRO-10). ``ts`` is the record's own time,
    stored for a field whose rule says so; the names of such fields are added to
    ``replaced``.
    """
    kinds = SCHEMAS.get(stream)
    rules = kinds.get(kind) if kinds is not None and isinstance(kind, str) else None
    if rules is None or (stream == STREAM_ACTIVITY and "text" in data):
        return None
    fields: dict[str, object] = {}
    for name, rule in rules.items():
        try:
            fields[name] = rule.check(data.get(name))
        except _UNUSABLE:
            if rule.required:
                return None
            if rule.record_time_default:
                fields[name] = ts
                if replaced is not None:
                    replaced.append(name)
            else:
                fields[name] = rule.default
    return fields


def _new_record(
    stream: str, record: Mapping[str, object], moment: datetime, replaced: list[str]
) -> dict[str, object] | None:
    """The record to store: version, time, kind, a random id and the checked fields."""
    if not isinstance(record, Mapping):
        return None
    kind = record.get("kind")
    ts = utc_text(moment)
    fields = _kind_fields(stream, kind, record, ts, replaced)
    if fields is None:
        return None
    return {"v": SCHEMA_VERSION, "ts": ts, "kind": kind, "id": secrets.token_hex(8), **fields}


def _is_version(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value == SCHEMA_VERSION


def _validated(stream: str, data: object) -> dict[str, object] | None:
    """A decoded line as a record of ``stream`` with every field checked again, or None."""
    if not isinstance(data, dict) or not _is_version(data.get("v")):
        return None
    record_id = data.get("id")
    if not isinstance(record_id, str) or not _RECORD_ID_RE.fullmatch(record_id):
        return None
    try:
        ts = utc_text(data.get("ts"))
    except _UNUSABLE:
        return None
    kind = data.get("kind")
    fields = _kind_fields(stream, kind, data, ts)
    if fields is None:
        return None
    return {"v": SCHEMA_VERSION, "ts": ts, "kind": kind, "id": record_id, **fields}


def _parsed(stream: str, line: bytes) -> dict[str, object] | None:
    """One line as a checked record; None for a blank, torn or invalid line."""
    if not line.strip():
        return None
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return _validated(stream, data)


def _encode(record: Mapping[str, object]) -> bytes:
    """The record as one ASCII line of compact JSON with its line break."""
    text = json.dumps(record, ensure_ascii=True, separators=(",", ":"))
    line = text.encode("ascii") + b"\n"
    if len(line) > MAX_LINE_BYTES:
        raise ValueError("ledger record too long")
    return line


# --- File access --------------------------------------------------------------------------


@contextmanager
def _locked(lock_path: Path) -> Iterator[None]:
    """The in-process lock, then an exclusive lock on the sidecar file of the stream.

    The sidecar lock also orders appends from other processes, such as a cron run started
    from the Hermes command line.
    """
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    with _process_lock:
        fd = os.open(lock_path, flags, FILE_MODE)
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)


def _last_byte(fd: int, size: int) -> bytes:
    with os.fdopen(fd, "rb", buffering=0, closefd=False) as handle:
        handle.seek(size - 1)
        return handle.read(1)


def _append_line(path: Path, line: bytes) -> None:
    """One whole line in one write on an append-only descriptor, then fsync.

    A trailing line torn by an earlier crash is closed first, so that the new record starts
    on a line of its own. A symbolic link at the path is refused, and a day file that holds
    MAX_DAY_FILE_BYTES takes no more records.
    """
    flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, FILE_MODE)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("the ledger day file is not a regular file")
        os.fchmod(fd, FILE_MODE)
        size = info.st_size
        if size >= MAX_DAY_FILE_BYTES:
            raise OSError("the ledger day file is full")
        data = b"\n" + line if size and _last_byte(fd, size) != b"\n" else line
        if os.write(fd, data) != len(data):
            raise OSError("short write to the ledger")
        os.fsync(fd)
    finally:
        os.close(fd)


class Ledger:
    """The two append-only streams under one data directory (see the module docstring)."""

    def __init__(
        self,
        root: Path,
        tz: tzinfo | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._root = Path(root)
        self._tz = tz if tz is not None else configured_zone(os.environ)
        self._clock = clock if clock is not None else _system_now
        # Day files (or the ledger directory) that existed but could not be read; a tool
        # reports them.
        self.read_failures = 0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Ledger | None:
        """The ledger of the configured data directory and zone; None without a directory."""
        source: Mapping[str, str] = os.environ if env is None else env
        root = data_dir(source)
        return None if root is None else cls(root, configured_zone(source))

    @property
    def root(self) -> Path:
        return self._root

    @property
    def tz(self) -> tzinfo:
        return self._tz

    def now(self) -> datetime:
        """The clock as an aware UTC instant cut to whole seconds, the precision of ``ts``."""
        return _as_utc(self._clock()).replace(microsecond=0)

    def today(self) -> date:
        """The local date of the clock."""
        return self.now().astimezone(self._tz).date()

    def day_file(self, stream: str, day: date) -> Path:
        """The file of one stream and local day; ValueError for an unknown stream."""
        if stream not in STREAMS:
            raise ValueError("unknown ledger stream")
        return self._root / LEDGER_DIR / f"{stream}-{day.isoformat()}{FILE_SUFFIX}"

    def day_bounds(self, day: date) -> tuple[datetime, datetime]:
        """The UTC instants of the local midnight that starts ``day`` and of the next one.

        A day across a daylight saving change lasts 23 or 25 hours. OverflowError for a day
        at an end of the calendar.
        """
        start = datetime.combine(day, time.min, tzinfo=self._tz).astimezone(UTC)
        following = datetime.combine(day + timedelta(days=1), time.min, tzinfo=self._tz)
        return start, following.astimezone(UTC)

    def append(self, stream: str, record: Mapping[str, object]) -> dict[str, object] | None:
        """Store one record; return it as stored, or None when it was refused or not written.

        Fills ``v``, ``ts`` (from the clock) and ``id``, and keeps only the fields of the
        record's kind, checked and cut to their limits. Earlier records are never changed
        (T-PRO-10 append-only). Never raises.
        """
        try:
            moment = self.now()
            replaced: list[str] = []
            stored = _new_record(stream, record, moment, replaced)
            if stored is None:
                kind = record.get("kind") if isinstance(record, Mapping) else None
                shown = kind if isinstance(kind, str) and kind in KIND_FIELDS else "unknown"
                _logger.warning("ledger: a record of kind %s was refused", shown)
                return None
            self._write_line(stream, moment.astimezone(self._tz).date(), _encode(stored))
            if replaced:
                _logger.warning(
                    "ledger: %s record without a usable %s; the record time was stored instead",
                    stored["kind"],
                    ", ".join(replaced),
                )
            return stored
        except Exception as exc:
            _logger.warning("ledger: append failed: %s", type(exc).__name__)
            return None

    def read_day(self, stream: str, day: date) -> list[dict[str, object]]:
        """Every valid record in the file of one local day, in the order written."""
        if stream not in STREAMS:
            return []
        records: list[dict[str, object]] = []
        for line in self._read_lines(self.day_file(stream, day)):
            record = _parsed(stream, line)
            if record is not None:
                records.append(record)
        return records

    def read_between(self, stream: str, start: datetime, end: datetime) -> list[dict[str, object]]:
        """Valid records with ``start <= ts < end``, oldest first; naive bounds are UTC.

        Reads the day files that exist for the days the range touches and one more on each
        side, so that a record filed under another A3_TIMEZONE is found as well. Only files
        that exist are opened, so a range of any width costs one directory listing plus the
        files in it, and a bound at an end of the calendar does not raise.
        """
        low, high = _as_utc(start), _as_utc(end)
        if stream not in STREAMS or high <= low:
            return []
        first, last = _shifted_day(low, self._tz, -1), _shifted_day(high, self._tz, 1)
        found: list[dict[str, object]] = []
        for day in self._days_on_disk(stream):
            if first <= day <= last:
                for record in self.read_day(stream, day):
                    moment = parse_utc(record.get("ts"))
                    if moment is not None and low <= moment < high:
                        found.append(record)
        return sorted(found, key=lambda record: text_of(record, "ts"))

    def read_local_day(self, stream: str, day: date) -> list[dict[str, object]]:
        """Valid records whose ``ts`` falls on the local ``day`` of the ledger's zone, oldest
        first. Unlike ``read_day``, which reads one file, this still finds the records of
        the day after A3_TIMEZONE changed, when they were filed under another zone's date.
        """
        try:
            start, end = self.day_bounds(day)
        except OverflowError:
            return []
        return self.read_between(stream, start, end)

    def pending_deliveries(self, since: datetime) -> list[dict[str, object]]:
        """Briefing, recap, alert and new-event records since ``since`` whose outcome is not
        final yet (``SETTLED_KINDS``).

        A record is pending when it carries an execution id and no later ``delivery`` record
        with a final outcome (``FINAL_OUTCOMES``) names it; its outcome can then be read from
        the Hermes delivery records. A ``queued`` outcome leaves it pending, because Hermes
        settles a queued delivery later.
        """
        pending: dict[str, dict[str, object]] = {}
        upto = self.now() + timedelta(seconds=1)
        for record in self.read_between(STREAM_DELIVERIES, since, upto):
            kind = text_of(record, "kind")
            if kind == KIND_DELIVERY:
                if text_of(record, "outcome") in FINAL_OUTCOMES:
                    for ref in strings_of(record, "refs"):
                        pending.pop(ref, None)
            elif kind in SETTLED_KINDS and text_of(record, "execution_id"):
                pending[text_of(record, "id")] = record
        return list(pending.values())

    def _read_failed(self, what: str, exc: OSError) -> None:
        self.read_failures += 1
        _logger.warning("ledger: %s could not be read: %s", what, type(exc).__name__)

    def _days_on_disk(self, stream: str) -> list[date]:
        """The local days that have a file of ``stream``, oldest first."""
        try:
            with os.scandir(self._root / LEDGER_DIR) as entries:
                names = [entry.name for entry in entries]
        except FileNotFoundError:
            return []
        except OSError as exc:
            self._read_failed("the ledger directory", exc)
            return []
        days: list[date] = []
        for name in names:
            match = _DAY_FILE_RE.fullmatch(name)
            if match is not None and match.group("stream") == stream:
                try:
                    days.append(date.fromisoformat(match.group("day")))
                except ValueError:
                    continue
        return sorted(days)

    def _read_lines(self, path: Path) -> list[bytes]:
        """The lines of a day file; a missing file is an empty day, an unreadable one counts.

        The file is opened without following a symbolic link and without waiting (a FIFO in
        its place would block an ordinary open), and only a regular file is read.
        """
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            return []
        except OSError as exc:
            self._read_failed("a day file", exc)
            return []
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("not a regular file")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                data = handle.read(MAX_DAY_FILE_BYTES + MAX_LINE_BYTES)
        except OSError as exc:
            self._read_failed("a day file", exc)
            return []
        finally:
            os.close(fd)
        return data.split(b"\n")

    def _ledger_directory(self) -> Path:
        """The ledger directory, created when missing and kept at mode 0700."""
        self._root.mkdir(mode=DIRECTORY_MODE, parents=True, exist_ok=True)
        directory = self._root / LEDGER_DIR
        directory.mkdir(mode=DIRECTORY_MODE, exist_ok=True)
        if stat.S_IMODE(directory.stat().st_mode) != DIRECTORY_MODE:
            directory.chmod(DIRECTORY_MODE)
        return directory

    def _write_line(self, stream: str, day: date, line: bytes) -> None:
        directory = self._ledger_directory()
        with _locked(directory / f"{stream}{LOCK_SUFFIX}"):
            _append_line(self.day_file(stream, day), line)
