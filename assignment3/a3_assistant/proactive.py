"""Proactive jobs: the morning briefing, the evening recap and the watcher (M6).

The three Hermes cron jobs ``a3-briefing``, ``a3-recap`` and ``a3-watcher`` (registered by
``a3_state.registration``) are answered by this module, not by a model. The plugin
registers ``make_pre_llm_call_hook``. In a cron run of one of the three jobs the hook runs
``run_job`` and returns ``{"action": "block", "message": text}``; Hermes then ends the turn
with that text and makes no model call, and the cron scheduler delivers the text to the
job's deliver target like any reply. Facts about Hermes v0.22.7 (read, not run; paths are
relative to its source tree):

- the hook result: agent/turn_context.py:849-895 collects the ``pre_llm_call`` results and
  keeps a block message after ``strip()`` (:888-890); the first block wins (:1232-1238);
  agent/conversation_loop.py:1611-1618 finalizes the turn with it and no inference request;
- the turn identity: ``ctx.current_cron_execution()`` (hermes_cli/plugins.py:411-414) is a
  context variable of the cron fire (cron/execution_identity.py:18-26, :51-54), None in a
  chat turn and in a delegated child; the hook worker runs in a copy of the caller's
  context (hermes_cli/plugins_dispatch.py:388-406), so the identity is visible here;
- a reply that starts with ``[SILENT]`` is a successful run with no delivery
  (gateway/response_filters.py:19-22, :141-157; cron/scheduler.py:3105-3110);
- the time limit: ``pre_llm_call`` is one of the hooks that Hermes runs under
  ``plugins.hook_callback_timeout``, 30 seconds by default (hermes_cli/plugins_dispatch.py:
  42-46, :183; hermes_cli/config_defaults.py:1704). A callback that takes longer is
  abandoned, the turn goes on WITHOUT the block (fail open, :421-433), and the callback is
  skipped for the next 60 seconds (:64). A run therefore keeps to ``RUN_BUDGET_SECONDS``:
  the upstream reads run in parallel threads with one deadline, and every marker request
  gets only the time that is left (the marker client alone may otherwise wait 29.6 s);
- the delivered text: the finalizer passes the reply through the ``transform_llm_output``
  hooks (agent/turn_finalizer.py:727-730, :509-548; the guard of this plugin only redacts;
  a held transform that fails would replace it, :550-564), explains only an empty reply
  or a fragment of at most 24 characters without a sentence end (:425-452), cron puts a
  provider fallback notice before it only after a provider switch made before the run
  (cron/scheduler.py:2613-2617), and the delivery adds a header and footer unless
  ``cron.wrap_response`` is false (cron/scheduler_delivery.py:1818-1838), takes ``MEDIA:``
  paths out of the text as attachments (:1847, gateway/platforms/base.py:1220-1225,
  :3203-3241) and redacts what looks like a credential (:1852);
- Telegram: the adapter converts the text to MarkdownV2 (plugins/platforms/telegram/
  adapter.py:3694, ``format_message`` at :5636-5735): ``[label](address)`` becomes a link,
  ``*text*`` and ``**text**`` emphasis, backticks code, ``~~text~~`` strikethrough and
  ``||text||`` hidden text; a pipe table, a task list or ``$$`` sends the raw text to
  Telegram's own parser instead (:1331-1347). External text could use any of these, so
  ``telegram_plain`` breaks them in every delivered and stored text.

What a run does (SPEC 5.1). ``run_job`` is the one job function of scheduled runs and of
run-now runs (T-PRO-07); a run whose ``scheduled_instant`` is None is ``run_now``.

- briefing and recap: claim the marker of the delivery slot (the scheduled local time of
  the day, or the execution of a run-now), read the upstreams, render
  (``briefing.render_briefing``, ``recap.render_recap``), write the deliveries record,
  confirm the marker, return the text. A slot already done gives ``SILENT_REPLY``; a claim
  found without a done marker means an earlier attempt died before it handed its text over,
  so the text goes out again as a catch-up that starts with ``CATCH_UP_PREFIX``.
- watcher: read the calendar, the unread inbox, recent mail (only when a meeting could
  alert) and the deadline radar, ``watcher.poll`` with the stored state, settle the
  delivery outcomes of earlier records from the Hermes delivery records (``reconcile``),
  claim a marker per alert and new event, render one message, write the records, confirm,
  save the state when it changed. An explicitly failed delivery is sent again, at most
  ``MAX_RETRIES`` times per record, as a new record that names the first (``retry_of``).
- every run writes one ``job_run`` record of the activity ledger and one JSON line on
  stderr (``component`` "a3-proactive"): the per-run trigger evidence of T-PRO-06, since
  such a run makes no model call and the routing proxy logs nothing for it.

Delivered and stored text is redacted (``guard.redact``) and made Telegram-plain here; the
renderers stay pure. Nothing here raises into a turn: a briefing or recap that fails gives
a short visible notice, the watcher gives ``SILENT_REPLY``, and the error is logged and
recorded. No mail is sent and no broker operation is used. Standard library only.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import sqlite3
import stat
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Literal, Protocol, cast
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import (
    briefing,
    calendar_intel,
    calendar_tools,
    deadline_tools,
    google_client,
    guard,
    recap,
    search_tools,
    watcher,
    weather_tools,
)
from .activity import ActivityRecorder, cron_trigger
from .calendar_tools import Event
from .common import UpstreamError
from .ledger import (
    DELIVERED_KINDS,
    FINAL_OUTCOMES,
    KIND_ALERT,
    KIND_BRIEFING,
    KIND_DELIVERY,
    KIND_JOB_RUN,
    KIND_NEW_EVENT,
    KIND_RECAP,
    OUTCOME_DELIVERED,
    OUTCOME_QUEUED,
    OUTCOME_UNKNOWN,
    STREAM_ACTIVITY,
    STREAM_DELIVERIES,
    Ledger,
    data_dir,
    latest_outcomes,
    parse_utc,
    superseded_ids,
    text_of,
    utc_text,
)
from .proactive_types import (
    ALERT_MAX_CHARS,
    BRIEFING_JOB,
    BRIEFING_MAX_CHARS,
    DELIVERY_CHANNEL,
    PROACTIVE_JOBS,
    RECAP_JOB,
    RECAP_MAX_CHARS,
    SILENT_REPLY,
    TRIGGER_RUN_NOW,
    TRIGGER_SCHEDULE,
    WATCHER_JOB,
    DayForecast,
    DeadlineItem,
    Forecast,
    JobOutcome,
    MailItem,
    NewsItem,
    ProactiveSources,
    SourceError,
    SourceFailure,
)

COMPONENT = "a3-proactive"
LOG_KIND = "job_run"
JOB_SOURCE = "cron"

# A redelivery after a claim that was never confirmed (SPEC 5.1, decision 4).
CATCH_UP_PREFIX = "(Catch-up) "
# A resend after an explicitly failed delivery names the time of the first attempt.
RESEND_PREFIX = "(Resent, first try {clock}) "
MAX_RETRIES = 3
# How far back a failed delivery is still worth sending again; a lead alert (meeting or
# catch-up) whose event began more than ALERT_RETRY_GRACE ago is not sent again at all.
RETRY_WINDOW = timedelta(hours=12)
ALERT_RETRY_GRACE = timedelta(hours=1)
# The two lead alerts of an event share one marker slot (``alert_slot_id``).
LEAD_ALERT_KINDS: frozenset[str] = frozenset({watcher.ALERT_MEETING, watcher.ALERT_CATCH_UP})
LEAD_SLOT_KIND = "lead"
# The grace of the daily jobs (``a3_state.registration``): a run-now inside it may take the
# place of the day's scheduled occurrence (``_taken_occurrence``).
DAILY_GRACE = timedelta(minutes=120)
# Pending deliveries records are settled from the Hermes records of this long ago; one
# that Hermes has not settled after GIVE_UP_AFTER is recorded as unknown (never retried).
RECONCILE_WINDOW = timedelta(days=2)
GIVE_UP_AFTER = timedelta(hours=24)
# How long a reconciliation waits for another one of this process to finish.
RECONCILE_WAIT_SECONDS = 3.0

# Time limits of one run (see the module docstring): the whole run, one marker request,
# what is kept back for the records and confirmations after the reads, and the floor below
# which a marker request is not made at all.
RUN_BUDGET_SECONDS = 24.0
MARKER_REQUEST_SECONDS = 6.0
AFTER_READS_SECONDS = 6.0
MIN_MARKER_SECONDS = 0.5
READ_SECONDS = 14.0
MIN_READ_SECONDS = 1.0
SQLITE_TIMEOUT_SECONDS = 1.0

# The upstream queries (SPEC 5.1). The briefing reads up to 20 unread or starred messages so
# that the renderer can show 5 and count the rest (decision 11).
BRIEFING_MAIL_QUERY = "in:inbox (is:unread OR is:starred)"
BRIEFING_MAIL_LIMIT = 20
WATCHER_MAIL_QUERY = "is:unread in:inbox"
WATCHER_MAIL_LIMIT = 20
RECENT_MAIL_QUERY = "in:inbox newer_than:14d"
RECENT_MAIL_LIMIT = 25
DRAFTS_QUERY = "in:drafts"
DRAFTS_LIMIT = 10
FORECAST_DAYS = 2
NEWS_LIMIT = 3
NEWS_QUERY_ENV = "A3_BRIEFING_NEWS_QUERY"
DEFAULT_NEWS_QUERY = "coastal ecology research news"
DEADLINES_SWITCH_ENV = briefing.BRIEFING_DEADLINES_ENV
# The recap reads the pending send approvals through the reader that the plugin entry point
# passes in (``send_tools.pending_count``, over the broker's existing read-only
# ``send.pending`` listing; no broker operation is added). Without a reader they are named
# as not read.
APPROVALS_NOT_READ = "no approval list is available to the scheduled jobs"
LEDGER_MISSING = "no data directory could be found"
LEDGER_UNREADABLE = "a ledger file could not be read"
# A watcher meeting alert needs recent mail for its context only when an event is in
# progress or starts within the lead time plus this margin.
MEETING_MARGIN = timedelta(minutes=10)

HERMES_HOME_ENV = "HERMES_HOME"
PROFILE_FILE = Path("memories") / "USER.md"
MAX_PROFILE_BYTES = 64 * 1024
MAX_PEOPLE = 20
MAX_NAME_CHARS = 60
WATCHER_STATE_FILE = "watcher-state.json"
MAX_STATE_BYTES = 1024 * 1024
FILE_MODE = 0o600
DIRECTORY_MODE = 0o700

# The settings of the two daily slots, with the defaults of a3_state.registration, for the
# case that the state sync package cannot be imported (decision 3).
TIMEZONE_ENV = calendar_tools.TIMEZONE_ENV
BRIEFING_TIME_ENV = "A3_BRIEFING_TIME"
RECAP_TIME_ENV = "A3_RECAP_TIME"
DEFAULT_BRIEFING_TIME = "08:00"
DEFAULT_RECAP_TIME = "18:00"
_CLOCK = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")

DECISION_DELIVER = "deliver"
DECISION_SKIP = "skip"
DECISION_DELIVER_DEGRADED = "deliver_degraded"
STATUS_UNCONFIRMED = "exists_unconfirmed"
STATUS_DONE = "exists_done"
STATUS_UNCLAIMED = "unclaimed"
STATUS_DEGRADED = "degraded"
# The answers of the marker service's read-only peek that say something about the slot.
PEEK_STATUSES: frozenset[str] = frozenset({STATUS_UNCLAIMED, STATUS_DONE, STATUS_UNCONFIRMED})
RUN_DELIVERED = "delivered"
RUN_SILENT = "silent"
RUN_SKIPPED = "skipped"
RUN_ERROR = "error"

# Telegram markup that external text could carry (see the module docstring).
_LINK_OPENING = re.compile(r"\]\s*\(")
_REPEATED_MARK = re.compile(r"([|~$])\1+")
_MEDIA_TAG = re.compile(r"(media):", re.IGNORECASE)
_DOUBLE_BRACKET = re.compile(r"\[(?=\[)")
# The asterisk operator (U+2217) looks like an asterisk, so "5*3" still reads "5 times 3",
# but no Hermes or Telegram rule acts on it (built with chr(): repository files are ASCII).
ASTERISK_LOOKALIKE = chr(0x2217)
_MARK_SWAPS = str.maketrans({"`": "'", "*": ASTERISK_LOOKALIKE})

_PEOPLE_LINE = re.compile(r"^[ \t]*people[ \t]*:(?P<rest>.*)$", re.I | re.M)
_PAREN_NOTE = re.compile(r"\([^()]*\)")
_HONORIFICS = frozenset(
    {"dr", "prof", "professor", "mr", "mrs", "ms", "mx", "miss", "sir", "dame", "rev"}
)

_logger = logging.getLogger("a3_assistant.proactive")
_reported_lock = threading.Lock()
_reported: set[str] = set()
# Reconciliations of this process take turns (see ``reconcile``).
_reconcile_lock = threading.Lock()


def _report_once(message: str) -> None:
    """Log a problem once per process (a bad setting, a missing file); never a value."""
    with _reported_lock:
        if message in _reported:
            return
        _reported.add(message)
    _logger.warning("proactive: %s", message)


# --- Telegram-plain text --------------------------------------------------------------------


def telegram_plain(text: str) -> str:
    """``text`` with the markup that Hermes or Telegram would act on broken (decision 13).

    ``[label](address)`` loses its link (a space before the parenthesis), runs of ``|``,
    ``~`` and ``$`` become one character (hidden text, strikethrough, the switch to the
    raw parser), backticks become quotes (code), every asterisk becomes
    ``ASTERISK_LOOKALIKE`` (emphasis; it looks the same, so "5*3 = 15" keeps its
    meaning), ``MEDIA:`` gets a space (an attachment path) and ``[[`` a space (a voice or
    document directive). Text without these marks is returned unchanged; the result is
    stable when the function is applied again.
    """
    plain = _LINK_OPENING.sub("] (", text)
    plain = _REPEATED_MARK.sub(r"\1", plain)
    plain = _MEDIA_TAG.sub(r"\1 :", plain)
    plain = _DOUBLE_BRACKET.sub("[ ", plain)
    return plain.translate(_MARK_SWAPS)


# --- Silence markers ------------------------------------------------------------------------

# The markers by which Hermes v0.22.7 drops a cron reply (gateway/response_filters.py,
# ``LIVE_GATEWAY_SILENT_MARKERS``), the two Chinese words built with chr(): repository files
# are ASCII.
_QUIET = chr(0x9759) + chr(0x9ED8)
_SILENT_WORD = chr(0x6C89) + chr(0x9ED8)
HERMES_SILENCE_MARKERS: frozenset[str] = frozenset(
    {"[SILENT]", "SILENT", "NO_REPLY", "NO REPLY"}
    | {f"[{_QUIET}]", _QUIET, f"[{_SILENT_WORD}]", _SILENT_WORD}
)
_BRACKETED_MARKERS: tuple[str, ...] = tuple(
    sorted(marker for marker in HERMES_SILENCE_MARKERS if marker.startswith("["))
)
_MARKER_LENGTH_CAP = 64
# The closing line put after a text whose last line Hermes would read as a marker.
SILENCE_GUARD_LINE = "(end of message)"


def _edge_punctuation(character: str) -> bool:
    return character not in "[]" and unicodedata.category(character).startswith("P")


def _is_marker(line: str) -> bool:
    """Hermes ``is_intentional_silence_response`` for one line: at most 64 characters that,
    with or without stray punctuation at the edges, read as a marker in any case."""
    stripped = line.strip()
    if not 0 < len(stripped) <= _MARKER_LENGTH_CAP:
        return False
    start, end = 0, len(stripped)
    while start < end and _edge_punctuation(stripped[start]):
        start += 1
    while end > start and _edge_punctuation(stripped[end - 1]):
        end -= 1
    forms = {stripped, stripped[start:end].strip()}
    return any(" ".join(form.upper().split()) in HERMES_SILENCE_MARKERS for form in forms)


def reads_as_silence(text: str) -> bool:
    """True when Hermes would drop ``text`` as a silent cron reply
    (``is_autonomous_silence_response``): it opens with a bracketed marker, or the whole
    text, its first line or its last line is a marker."""
    stripped = text.strip()
    if not stripped:
        return False
    lines = [line for line in stripped.splitlines() if line.strip()]
    if stripped.upper().startswith(_BRACKETED_MARKERS):
        return True
    return any(_is_marker(candidate) for candidate in (stripped, lines[0], lines[-1]))


def silence_safe(text: str, limit: int) -> str:
    """``text``, closed with ``SILENCE_GUARD_LINE`` when Hermes would read it as silence.

    Every renderer begins with a line of its own and ends its lines with text of its own,
    but an item whose external text ends a message could still read as "[SILENT]" and make
    Hermes drop the whole delivery while the ledger records it as handed over. The guard
    line keeps the text within ``limit``.
    """
    if not reads_as_silence(text):
        return text
    tail = "\n" + SILENCE_GUARD_LINE
    return briefing.cut_to(text, max(0, limit - len(tail))) + tail


# --- Profile people (decision 10) -----------------------------------------------------------


def _name_word(word: str) -> bool:
    """A word of a name: it starts with a capital and holds letters, hyphens, apostrophes."""
    letters = word.replace("-", "").replace("'", "")
    return bool(letters) and word[0].isupper() and letters.isalpha()


def people_from_text(text: str) -> tuple[str, ...]:
    """The full names on the "People:" line of a profile, without roles, honorifics such as
    "Dr." or the notes in parentheses ("advisor Dr. Osric Pell (prefers ...)" gives
    "Osric Pell"). A name is the run of capitalised words that ends an entry; entries are
    separated by semicolons. Empty when there is no such line."""
    match = _PEOPLE_LINE.search(text)
    if match is None:
        return ()
    rest = _PAREN_NOTE.sub(" ", match.group("rest"))
    names: list[str] = []
    for entry in rest.split(";"):
        words = [word.strip(".,:") for word in entry.split()]
        words = [word for word in words if word and word.lower() not in _HONORIFICS]
        run: list[str] = []
        for word in reversed(words):
            if not _name_word(word):
                break
            run.append(word)
        name = " ".join(reversed(run))[:MAX_NAME_CHARS].strip()
        if name:
            names.append(name)
    return tuple(dict.fromkeys(names))[:MAX_PEOPLE]


def _read_regular_file(path: Path, limit: int) -> bytes:
    """At most ``limit`` bytes of a regular file, opened without following a link or
    waiting on a special file. Raises OSError (FileNotFoundError when it is missing)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read(limit)
    finally:
        os.close(fd)


def profile_people(env: Mapping[str, str]) -> tuple[str, ...]:
    """The people of ``$HERMES_HOME/memories/USER.md`` (seeded from profile/memories/USER.md).

    Read at every call. Only a home that HERMES_HOME names is read: without it, and for a
    missing or unreadable file, the answer is empty and the problem is logged once (people
    are optional context; nothing here fails a run or a tool).
    """
    home = _setting(env, HERMES_HOME_ENV)
    if not home:
        _report_once("HERMES_HOME is not set, so the profile people are not read")
        return ()
    try:
        data = _read_regular_file(Path(home).expanduser() / PROFILE_FILE, MAX_PROFILE_BYTES)
    except FileNotFoundError:
        _report_once("the profile file memories/USER.md is missing; no profile people")
        return ()
    except (OSError, ValueError) as exc:
        _report_once(f"the profile file could not be read ({type(exc).__name__})")
        return ()
    return people_from_text(data.decode("utf-8", "replace"))


@dataclass(frozen=True)
class ProfilePeople:
    """The one source of profile people for the watcher and for ``meeting_prep``."""

    env: Mapping[str, str]

    def __call__(self) -> tuple[str, ...]:
        return profile_people(self.env)


# --- Settings -------------------------------------------------------------------------------


def _setting(env: Mapping[str, str], name: str) -> str:
    try:
        value = env.get(name, "")
    except Exception:  # not a mapping: nothing can be read from it
        return ""
    return value.strip() if isinstance(value, str) else ""


def _zone_name(env: Mapping[str, str]) -> str:
    """A3_TIMEZONE when the zone database knows it, else the default zone."""
    name = _setting(env, TIMEZONE_ENV)
    if name:
        try:
            ZoneInfo(name)
            return name
        except Exception:
            _report_once(f"{TIMEZONE_ENV} is not a known time zone; using the default")
    return calendar_tools.DEFAULT_TIMEZONE


def _strict_clock(env: Mapping[str, str], name: str, default: str) -> str:
    """HH:MM from 00:00 to 23:59, the rule of a3_state.registration; else ``default``."""
    value = _setting(env, name)
    if not value:
        return default
    if _CLOCK.fullmatch(value) is None:
        _report_once(f"{name} is not a time of day as HH:MM; using {default}")
        return default
    return value


def schedule_settings(env: Mapping[str, str]) -> tuple[str, str, str]:
    """(zone name, briefing HH:MM, recap HH:MM) of the two daily jobs.

    Read with ``a3_state.registration.JobSettings`` when the state sync package can be
    imported, so the schedule and the marker slot use one parser; otherwise with the same
    strict rule and the same defaults (decision 3).
    """
    try:
        from a3_state.registration import JobSettings

        settings = JobSettings.from_env(env)
        for problem in settings.problems:
            _report_once(problem)
        return (
            settings.timezone,
            f"{settings.briefing_time:%H:%M}",
            f"{settings.recap_time:%H:%M}",
        )
    except Exception:
        return (
            _zone_name(env),
            _strict_clock(env, BRIEFING_TIME_ENV, DEFAULT_BRIEFING_TIME),
            _strict_clock(env, RECAP_TIME_ENV, DEFAULT_RECAP_TIME),
        )


def _switch(env: Mapping[str, str], name: str, default: bool) -> bool:
    reader = briefing.SettingsReader(env)
    value = reader.switch(name, default)
    for problem in reader.problems:
        _report_once(problem)
    return value


# --- Live upstreams -------------------------------------------------------------------------


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _tool_answer(text: str, part: str) -> dict[str, Any]:
    """A tool's JSON answer; SourceError for a refusal or for text that is not an answer."""
    try:
        data = json.loads(text)
    except ValueError:
        raise SourceError(part, "the answer could not be read") from None
    if not isinstance(data, dict):
        raise SourceError(part, "the answer could not be read")
    if data.get("ok") is not True:
        error = data.get("error")
        message = error.get("message") if isinstance(error, dict) else None
        raise SourceError(part, message if isinstance(message, str) else "no answer")
    return data


class LiveSources:
    """``ProactiveSources`` over the plugin's own data paths (SPEC 5.1).

    Calendar and mail go through ``google_client.get_client()`` (the broker of ADR 0041 in
    the deployment); mail is parsed by ``calendar_intel.fetch_mail_items``, the parser path
    of ``email_list_unread`` (decision 11). Weather and news go through the weather and
    search tools with their own transports, deadlines through the deadline-radar skill
    module with an explicit clock (T-SKILL-04), and the pending send approvals through the
    ``approvals`` reader that the plugin entry point passes in. Every failure becomes a
    ``SourceError``.
    """

    def __init__(
        self,
        env: Mapping[str, str],
        tz: ZoneInfo,
        approvals: Callable[[], int] | None = None,
    ) -> None:
        self._env = env
        self._tz = tz
        self._approvals = approvals

    def events(self, start: datetime, end: datetime) -> list[Event]:
        calendar = _setting(self._env, calendar_tools.CALENDAR_ID_ENV)
        try:
            raw = google_client.get_client().list_events(
                calendar or calendar_tools.DEFAULT_CALENDAR_ID,
                start.isoformat(),
                end.isoformat(),
                calendar_tools.FETCH_LIMIT,
            )
            return calendar_tools.parse_events(raw, self._tz)
        except UpstreamError as exc:
            raise SourceError("calendar", exc.message) from None

    def mail(self, query: str, limit: int) -> list[MailItem]:
        try:
            return calendar_intel.fetch_mail_items(query, limit)
        except UpstreamError as exc:
            raise SourceError("mail", exc.message) from None

    def forecast(self, location: str, days: int) -> Forecast:
        data = _tool_answer(
            weather_tools.weather_forecast({"location": location, "days": days}), "weather"
        )
        rows = data.get("days")
        forecast: list[DayForecast] = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            try:
                day = date.fromisoformat(str(row.get("date")))
            except ValueError:
                continue
            condition = row.get("condition")
            forecast.append(
                DayForecast(
                    day=day,
                    high=_number(row.get("high")),
                    low=_number(row.get("low")),
                    rain_chance_percent=_number(row.get("rain_chance_percent")),
                    condition=condition if isinstance(condition, str) else "unknown conditions",
                    wind_max_kmh=_number(row.get("wind_max_kmh")),
                )
            )
        place = data.get("place")
        unit = data.get("temperature_unit")
        return Forecast(
            place=place if isinstance(place, str) and place else location,
            current_temperature=_number(data.get("current_temperature")),
            days=tuple(forecast),
            unit=unit if isinstance(unit, str) and unit else "C",
        )

    def deadlines(self, now: datetime, days: int) -> list[DeadlineItem]:
        try:
            module = deadline_tools.load_skill_module()
        except Exception:
            raise SourceError("deadlines", "the deadline-radar skill is not available") from None
        # The skill works in naive local time; it gets the clock of this run in A3_TIMEZONE.
        local = _aware(now).astimezone(self._tz).replace(tzinfo=None, second=0, microsecond=0)
        try:
            views = module.due_soon(module.resolve_store_path(), local, days)
            return [self._deadline(view) for view in views if isinstance(view, dict)]
        except OSError:
            raise SourceError("deadlines", "the deadline store could not be read") from None
        except Exception as exc:
            message = getattr(exc, "message", None)
            reason = message if isinstance(message, str) else type(exc).__name__
            raise SourceError("deadlines", reason) from None

    def _deadline(self, view: Mapping[str, Any]) -> DeadlineItem:
        due_text = str(view.get("due", ""))
        if "T" in due_text:
            local = datetime.strptime(due_text, "%Y-%m-%dT%H:%M")
        else:
            local = datetime.strptime(due_text, "%Y-%m-%d").replace(hour=23, minute=59)
        course = view.get("course")
        return DeadlineItem(
            deadline_id=str(view.get("id", "")),
            title=str(view.get("title", "")),
            due=local.replace(tzinfo=self._tz),
            urgency=str(view.get("urgency", "")),
            course=course if isinstance(course, str) else "",
        )

    def news(self, query: str, limit: int) -> list[NewsItem]:
        data = _tool_answer(search_tools.search_web({"query": query, "max_results": limit}), "news")
        items: list[NewsItem] = []
        results = data.get("untrusted_results")
        for result in results if isinstance(results, list) else []:
            if not isinstance(result, dict):
                continue
            title, url = result.get("title"), result.get("url")
            if not isinstance(title, str) or not isinstance(url, str):
                continue
            try:
                source = urlsplit(url).hostname or ""
            except ValueError:
                source = ""
            items.append(NewsItem(title=title, source=source, url=url))
        return items

    def pending_approvals(self) -> int:
        """The number of send requests waiting for the owner's approval (T-PRO-02: the
        approvals that exist in state), from the reader given at construction."""
        reader = self._approvals
        if reader is None:
            raise SourceError("approvals", APPROVALS_NOT_READ)
        try:
            count = reader()
        except UpstreamError as exc:
            raise SourceError("approvals", exc.message) from None
        except Exception as exc:
            raise SourceError("approvals", f"unexpected error ({type(exc).__name__})") from None
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise SourceError("approvals", "the answer could not be used")
        return count


# --- Markers (ADR 0050 points 10 to 13) -----------------------------------------------------


OnUnconfirmed = Literal["skip", "redeliver"]


class MarkerPort(Protocol):
    """What a run needs of ``a3_state.service.MarkerClient``."""

    def claim(self, job: str, slot: str, *, on_unconfirmed: OnUnconfirmed = "skip") -> object: ...

    def confirm(self, job: str, slot: str) -> object: ...


MarkerFactory = Callable[[float], "MarkerPort | None"]


def marker_factory(env: Mapping[str, str]) -> MarkerFactory:
    """A factory of marker clients with a given timeout, over the daemon's socket in the
    runtime directory of ``a3_state.config`` (A3_STATE_RUNTIME_DIR). It gives None when the
    state sync package cannot be imported; a run then delivers once, flagged degraded. A
    missing runtime directory or a daemon that does not answer is the client's own
    degraded answer."""

    def make(timeout: float) -> MarkerPort | None:
        try:
            from a3_state.config import load_settings
            from a3_state.service import MarkerClient
        except Exception:  # the package is not on the import path of this process
            return None
        try:
            return MarkerClient(load_settings(env).runtime_dir, timeout=timeout)
        except Exception:
            return None

    return make


@dataclass(frozen=True)
class SlotSpec:
    """How a delivery slot is named: ``daily`` (a local time of day in a zone) or ``event``
    (an identifier that ``a3_state.markers.event_slot`` hashes, so any key fits the slot
    rules of the marker module)."""

    kind: Literal["daily", "event"]
    value: str
    zone: str = ""


def slot_name(spec: SlotSpec, now: datetime) -> str:
    """The marker slot of ``spec`` at ``now``. Raises when the marker module is missing."""
    from a3_state.markers import daily_slot, event_slot

    if spec.kind == "daily":
        return daily_slot(now, spec.zone, spec.value)
    return event_slot(spec.value)


@dataclass(frozen=True)
class Claim:
    """What a run got for one slot. ``catch_up`` is a redelivery after a claim without a
    done marker; ``slot`` is empty when no marker request was made (degraded)."""

    decision: str
    status: str
    degraded: bool
    reason: str = ""
    catch_up: bool = False
    slot: str = ""


def _degraded(reason: str) -> Claim:
    return Claim(DECISION_DELIVER_DEGRADED, STATUS_DEGRADED, True, reason)


# --- Dependencies ---------------------------------------------------------------------------


def _system_now() -> datetime:
    return datetime.now(UTC)


def _stderr_line(line: str) -> None:
    try:
        sys.stderr.write(line + "\n")
        sys.stderr.flush()
    except Exception:  # a closed stream must not fail a run
        pass


def _no_checkpoint(stage: str) -> None:
    return None


def _no_people() -> Sequence[str]:
    return ()


@dataclass
class ProactiveDeps:
    """What a run reads and writes, injected so that tests pass fakes (SPEC 5.1).

    ``ledger`` and ``markers`` are factories: a ledger (None without a data directory) and
    a marker client with a timeout (None when markers cannot be used). ``redact`` is the
    guard's redaction (None: ``guard.redact`` over ``env``). ``hermes_home`` holds the
    Hermes cron databases that ``reconcile`` reads. ``checkpoint`` is told each stage of a
    run ("claimed", "rendered", "recorded", "confirmed"); the kill-and-restore tests stop a
    run there.
    """

    sources: ProactiveSources
    ledger: Callable[[], Ledger | None]
    markers: MarkerFactory
    env: Mapping[str, str]
    clock: Callable[[], datetime] = _system_now
    monotonic: Callable[[], float] = time.monotonic
    redact: Callable[[str], str] | None = None
    people: Callable[[], Sequence[str]] = _no_people
    log: Callable[[str], None] = _stderr_line
    hermes_home: Path | None = None
    budget_seconds: float = RUN_BUDGET_SECONDS
    checkpoint: Callable[[str], None] = _no_checkpoint


def hermes_home(env: Mapping[str, str]) -> Path | None:
    """The Hermes home: HERMES_HOME, else the Hermes default ``~/.hermes``."""
    home = _setting(env, HERMES_HOME_ENV)
    try:
        return Path(home).expanduser() if home else Path.home() / ".hermes"
    except (RuntimeError, OSError):
        return None


def live_deps(
    env: Mapping[str, str] | None = None,
    *,
    redact: Callable[[str], str] | None = None,
    people: Callable[[], Sequence[str]] | None = None,
    approvals: Callable[[], int] | None = None,
) -> ProactiveDeps:
    """The dependencies of a run inside Hermes, read from ``env`` (the process environment
    when None) at the time of the run. ``approvals`` counts the pending send approvals."""
    settings: Mapping[str, str] = os.environ if env is None else env
    tz = briefing.SettingsReader(settings).zone()
    return ProactiveDeps(
        sources=LiveSources(settings, tz, approvals),
        ledger=lambda: Ledger.from_env(settings),
        markers=marker_factory(settings),
        env=settings,
        redact=redact,
        people=people if people is not None else ProfilePeople(settings),
        hermes_home=hermes_home(settings),
    )


# --- Watcher state --------------------------------------------------------------------------


def watcher_state_path(env: Mapping[str, str]) -> Path | None:
    """``<data dir>/watcher-state.json``, beside the ledgers (in the snapshot set)."""
    root = data_dir(env)
    return None if root is None else root / WATCHER_STATE_FILE


def load_watcher_state(path: Path) -> dict[str, object] | None:
    """The stored watcher state; None for a first start or a file that cannot be used."""
    try:
        data = _read_regular_file(path, MAX_STATE_BYTES)
    except FileNotFoundError:
        return None
    except OSError as exc:
        _report_once(f"the watcher state could not be read ({type(exc).__name__})")
        return None
    return watcher.decode_state(data.decode("utf-8", "replace"))


def save_watcher_state(path: Path, state: Mapping[str, object]) -> bool:
    """Write the state through a private temporary file and an atomic rename; False when
    that failed (the next poll then compares with the older state, which loses nothing).
    A short write fails the save as well (as ``ledger._append_line`` does), so a cut
    state never replaces a whole one."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        path.parent.mkdir(mode=DIRECTORY_MODE, parents=True, exist_ok=True)
        data = watcher.encode_state(state).encode("ascii")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(temporary, flags, FILE_MODE)
        try:
            if os.write(fd, data) != len(data):
                raise OSError("short write of the watcher state")
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temporary, path)
        return True
    except (OSError, ValueError) as exc:
        _report_once(f"the watcher state could not be saved ({type(exc).__name__})")
        try:
            os.unlink(temporary)
        except OSError:
            pass
        return False


# --- Delivery outcomes from Hermes (SPEC 5.1 reconciliation) --------------------------------


@dataclass(frozen=True)
class HermesOutcome:
    """The settled outcome of one Hermes execution, as the ledger names outcomes."""

    outcome: str
    delivery_time: str | None
    error: str = ""


@dataclass(frozen=True)
class ReconcileReport:
    """What one reconciliation did: pending records looked at and records settled;
    ``skipped`` when another reconciliation of this process held the turn."""

    pending: int = 0
    settled: int = 0
    readable: bool = True
    skipped: bool = False


# Outcome texts of the ledger; no Hermes error text is copied (it may name a chat id).
_FAILED_ERROR = "Hermes reported the delivery as failed"
_UNSETTLED_ERROR = "Hermes recorded no outcome for this run"
_ABNORMAL_ERROR = "the Hermes run did not finish normally"
_QUEUE_OUTCOMES: Mapping[str, str] = {
    "delivered": OUTCOME_DELIVERED,
    "failed": "failed",
    "suppressed": "suppressed",
    "unknown": OUTCOME_UNKNOWN,
}
_RUN_OUTCOMES: Mapping[str, str] = {
    "delivered": OUTCOME_DELIVERED,
    "failed": "failed",
    "suppressed": "suppressed",
    "suppressed_acked": "suppressed",
    "not_configured": "not_configured",
}


def _sqlite_rows(path: Path, query: str, ids: Sequence[str]) -> list[tuple[Any, ...]] | None:
    """The rows of a read-only query of one Hermes database; None when it cannot be read."""
    if not path.is_file():
        return None
    marks = ",".join("?" for _ in ids)
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=SQLITE_TIMEOUT_SECONDS
        )
        return [tuple(row) for row in connection.execute(query.format(marks=marks), list(ids))]
    except (sqlite3.Error, OSError, ValueError):
        return None
    finally:
        if connection is not None:
            connection.close()


def _settled_time(value: object) -> str | None:
    """A Hermes time stamp (ISO 8601 with offset) in the ledger's UTC form, or None."""
    try:
        return utc_text(value)
    except (TypeError, ValueError, OverflowError):
        return None


def hermes_outcomes(home: Path, execution_ids: Sequence[str]) -> dict[str, HermesOutcome] | None:
    """The settled delivery outcome of each execution that Hermes has settled.

    Read-only (``mode=ro``): ``cron/deliveries.db`` (tables ``deliveries`` and
    ``delivery_tombstones``: execution id, status, finish time) is the authority for a send
    that went through the delivery queue, because it keeps ``unknown`` (a gateway died while
    sending) apart from ``failed``; ``cron/executions.db`` (table ``executions``: id,
    status, delivery outcome, finish time) for every other run. ``queued`` and a run that is
    still claimed or running are not settled. A run that ended failed, unknown, cancelled or
    missed gives ``unknown``: whether its text left is not known, so it is never retried (at
    most once wins). None when neither database can be read.

    Hermes writes ``failed`` into the execution ledger for a queued send that it fenced as
    ``unknown`` as well (cron/delivery_outcome.py:22-25), and never retries such a send. An
    execution's ``failed`` is therefore taken only when the queue (both of its tables) was
    read and holds nothing for that execution, which means the hand-over to the queue itself
    failed. While the queue cannot be read such a run is left unsettled: a later
    reconciliation reads the queue's own outcome, and ``GIVE_UP_AFTER`` books it unknown.
    """
    ids = [value for value in dict.fromkeys(execution_ids) if value][:500]
    if not ids:
        return {}
    cron = home / "cron"
    queue = _sqlite_rows(
        cron / "deliveries.db",
        "SELECT execution_id, status, finished_at FROM deliveries WHERE execution_id IN ({marks})",
        ids,
    )
    tombstones = _sqlite_rows(
        cron / "deliveries.db",
        "SELECT execution_id, terminal_status, finished_at FROM delivery_tombstones "
        "WHERE execution_id IN ({marks})",
        ids,
    )
    runs = _sqlite_rows(
        cron / "executions.db",
        "SELECT id, status, delivery_outcome, finished_at FROM executions WHERE id IN ({marks})",
        ids,
    )
    if queue is None and runs is None:
        return None
    queue_read = queue is not None and tombstones is not None
    found: dict[str, HermesOutcome] = {}
    queued: set[str] = set()
    for execution_id, status, finished in [*(tombstones or []), *(queue or [])]:
        outcome = _QUEUE_OUTCOMES.get(str(status))
        if outcome is None:
            queued.add(str(execution_id))
            continue
        delivered_at = _settled_time(finished) if outcome == OUTCOME_DELIVERED else None
        error = _FAILED_ERROR if outcome == "failed" else ""
        found[str(execution_id)] = HermesOutcome(outcome, delivered_at, error)
    for execution_id, status, delivery_outcome, finished in runs or []:
        key = str(execution_id)
        if key in found or key in queued or status in ("claimed", "running"):
            continue
        if status != "completed":
            found[key] = HermesOutcome(OUTCOME_UNKNOWN, None, _ABNORMAL_ERROR)
            continue
        outcome = _RUN_OUTCOMES.get(str(delivery_outcome))
        if delivery_outcome == "queued":
            continue
        if outcome == "failed" and not queue_read:
            # Possibly a send the queue fenced as unknown: never booked as failed unread.
            continue
        if outcome is None:
            found[key] = HermesOutcome(OUTCOME_UNKNOWN, None, _UNSETTLED_ERROR)
            continue
        delivered_at = _settled_time(finished) if outcome == OUTCOME_DELIVERED else None
        found[key] = HermesOutcome(
            outcome, delivered_at, _FAILED_ERROR if outcome == "failed" else ""
        )
    return found


def reconcile(ledger: Ledger, home: Path | None, now: datetime) -> ReconcileReport:
    """Append a ``delivery`` record for each pending deliveries record whose execution Hermes
    has settled (decision 6: only outcomes in ``FINAL_OUTCOMES``, never ``queued``, which
    leaves the record pending). One record per execution names all its records. A record
    that Hermes has not settled after ``GIVE_UP_AFTER`` is recorded as unknown. Never raises.

    Hermes runs due jobs in parallel (the recap and a watcher poll can start in the same
    tick), so reconciliations of this process take turns (``_reconcile_lock``) and each reads
    the pending records only once it holds the lock: one execution gets one delivery record.
    A reconciliation that cannot get its turn within ``RECONCILE_WAIT_SECONDS`` is skipped;
    the one that holds the lock settles the same records.
    """
    if not _reconcile_lock.acquire(timeout=RECONCILE_WAIT_SECONDS):
        _logger.info("proactive: another reconciliation is running; this one is skipped")
        return ReconcileReport(skipped=True)
    try:
        return _reconcile(ledger, home, now)
    finally:
        _reconcile_lock.release()


def _reconcile(ledger: Ledger, home: Path | None, now: datetime) -> ReconcileReport:
    try:
        pending = ledger.pending_deliveries(_aware(now) - RECONCILE_WINDOW)
        if not pending:
            return ReconcileReport()
        by_execution: dict[str, list[dict[str, object]]] = {}
        for record in pending:
            by_execution.setdefault(text_of(record, "execution_id"), []).append(record)
        found = hermes_outcomes(home, list(by_execution)) if home is not None else None
        settled = 0
        for execution_id, records in by_execution.items():
            result = (found or {}).get(execution_id)
            if result is None:
                stale = [
                    record
                    for record in records
                    if (moment := parse_utc(record.get("ts"))) is not None
                    and moment < _aware(now) - GIVE_UP_AFTER
                ]
                if not stale:
                    continue
                records, result = stale, HermesOutcome(OUTCOME_UNKNOWN, None, _UNSETTLED_ERROR)
            if result.outcome not in FINAL_OUTCOMES:
                continue
            stored = ledger.append(
                STREAM_DELIVERIES,
                {
                    "kind": KIND_DELIVERY,
                    "refs": [text_of(record, "id") for record in records],
                    "execution_id": execution_id,
                    "outcome": result.outcome,
                    "delivery_time": result.delivery_time,
                    "error": result.error,
                },
            )
            settled += len(records) if stored is not None else 0
        return ReconcileReport(len(pending), settled, found is not None)
    except Exception as exc:
        _logger.warning("proactive: reconciliation failed: %s", type(exc).__name__)
        return ReconcileReport(readable=False)


@dataclass(frozen=True)
class Retry:
    """A failed delivery to send again: the first record and the number of this attempt."""

    original: Mapping[str, object]
    attempt: int


def retry_candidates(ledger: Ledger, now: datetime) -> list[Retry]:
    """Briefing, recap and alert records of the last ``RETRY_WINDOW`` whose newest attempt
    failed explicitly, oldest first, with fewer than ``MAX_RETRIES`` resends so far. The
    count comes from the ledger (records whose ``retry_of`` names the first one), not from
    the memory of this process (decision 7). A lead alert whose meeting began more than
    ``ALERT_RETRY_GRACE`` ago is not sent again (``_lead_alert_past``), and nothing is sent
    again after the local day (the ledger's zone) of its first try has ended."""
    moment = _aware(now)
    upto = moment + timedelta(seconds=1)
    records = ledger.read_between(STREAM_DELIVERIES, moment - RETRY_WINDOW, upto)
    outcomes = latest_outcomes(records)
    resends: dict[str, list[Mapping[str, object]]] = {}
    originals: list[Mapping[str, object]] = []
    for record in records:
        if text_of(record, "kind") not in DELIVERED_KINDS:
            continue
        first = text_of(record, "retry_of")
        if first:
            resends.setdefault(first, []).append(record)
        else:
            originals.append(record)
    candidates: list[Retry] = []
    today = moment.astimezone(ledger.tz).date()
    for original in originals:
        attempts = resends.get(text_of(original, "id"), [])
        if len(attempts) >= MAX_RETRIES:
            continue
        newest = attempts[-1] if attempts else original
        if text_of(outcomes.get(text_of(newest, "id"), {}), "outcome") != "failed":
            continue
        if _lead_alert_past(original, moment):
            continue
        tried = parse_utc(original.get("ts"))
        if tried is None or tried.astimezone(ledger.tz).date() != today:
            # A text of another day would say "today", "tomorrow" or a bare HH:MM of that
            # day (T-PRO-11): a resend goes out on the local day of its first try only.
            continue
        candidates.append(Retry(original, len(attempts) + 1))
    return candidates


def _lead_alert_past(record: Mapping[str, object], moment: datetime) -> bool:
    """True for a meeting or catch-up alert whose event began more than ALERT_RETRY_GRACE
    before ``moment``. Only a lead alert's ``when`` is the start of a meeting; a deadline
    alert keeps its due time there, and an overdue deadline is still worth sending again
    (only the retry window and the resend cap limit it)."""
    if text_of(record, "kind") != KIND_ALERT:
        return False
    if text_of(record, "alert_kind") not in LEAD_ALERT_KINDS:
        return False
    when = parse_utc(record.get("when"))
    return when is not None and when < moment - ALERT_RETRY_GRACE


# --- One run --------------------------------------------------------------------------------


def _aware(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _parse_instant(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return _aware(value)
    if isinstance(value, str) and value.strip():
        try:
            return _aware(datetime.fromisoformat(value.strip()))
        except ValueError:
            return None
    return None


def _function_name(function: Callable[..., object]) -> str:
    return f"{getattr(function, '__module__', '')}.{getattr(function, '__qualname__', '')}"


class _Budget:
    """The time a run may still use (``RUN_BUDGET_SECONDS`` in total)."""

    def __init__(self, monotonic: Callable[[], float], seconds: float) -> None:
        self._monotonic = monotonic
        self._end = monotonic() + max(0.0, seconds)

    def left(self) -> float:
        return self._end - self._monotonic()

    def take(self, cap: float, keep: float = 0.0) -> float:
        """At most ``cap`` seconds, leaving ``keep`` seconds for what comes after."""
        return min(cap, self.left() - keep)


def _collect(
    reads: Mapping[str, Callable[[], object]], parts: Mapping[str, str], seconds: float
) -> dict[str, object]:
    """Run each read in its own thread and wait at most ``seconds`` for all of them.

    A read gives its value, the failure of its ``SourceError``, a ``SourceFailure`` naming
    the error type for any other exception, or a ``SourceFailure`` that says it did not
    answer in time. A read still running is left behind (its thread is a daemon); waiting
    is one call, never a loop.
    """
    if not reads:
        return {}
    lock = threading.Lock()
    finished = threading.Event()
    results: dict[str, object] = {}
    open_reads = [len(reads)]

    def run(name: str, read: Callable[[], object]) -> None:
        try:
            value: object = read()
        except SourceError as exc:
            value = exc.failure()
        except Exception as exc:
            value = SourceFailure(parts[name], f"unexpected error ({type(exc).__name__})")
        with lock:
            results[name] = value
            open_reads[0] -= 1
            if open_reads[0] == 0:
                finished.set()

    for name, read in reads.items():
        try:
            threading.Thread(
                target=run, args=(name, read), name=f"a3-proactive-{name}", daemon=True
            ).start()
        except RuntimeError:
            with lock:
                results[name] = SourceFailure(parts[name], "no reader thread could be started")
                open_reads[0] -= 1
                if open_reads[0] == 0:
                    finished.set()
    finished.wait(max(0.0, seconds))
    with lock:
        snapshot = dict(results)
    late = f"no answer within {max(0.0, seconds):.1f} seconds"
    return {name: snapshot.get(name, SourceFailure(parts[name], late)) for name in reads}


def _count_of(value: object, part: str) -> int | SourceFailure:
    """A count read by ``_collect``, or the failure of that read."""
    if isinstance(value, SourceFailure):
        return value
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return SourceFailure(part, "the answer could not be used")


def _list_of[T](value: object, part: str) -> list[T] | SourceFailure:
    if isinstance(value, SourceFailure):
        return value
    if isinstance(value, list):
        return cast("list[T]", value)
    return SourceFailure(part, "the answer could not be used")


class _Run:
    """The state of one run: its identity, its clock and budget, and the steps it shares."""

    def __init__(self, execution: object, deps: ProactiveDeps) -> None:
        self.deps = deps
        self.env = deps.env
        self.job = _text(getattr(execution, "job_name", None))
        self.execution_id = _text(getattr(execution, "execution_id", None))
        self.source = _text(getattr(execution, "source", None))
        instant = getattr(execution, "scheduled_instant", None)
        self.trigger, self.operator_path = cron_trigger(self.source, instant)
        self.scheduled = _parse_instant(instant)
        self.started = deps.monotonic()
        self.budget = _Budget(deps.monotonic, deps.budget_seconds)
        self.now = _aware(deps.clock())
        self.tz: tzinfo = briefing.SettingsReader(deps.env).zone()
        self.result = RUN_ERROR
        self.items = 0
        self.catch_up = False
        self.decision = ""
        # The daily slot that a run-now took over (``_taken_occurrence``), for the log line.
        self.taken_slot = ""
        self._ledger: Ledger | None = None
        self._ledger_read = False

    @property
    def trigger_time(self) -> datetime:
        """The scheduled instant of a scheduled run; the start of a run-now (T-PRO-10)."""
        return self.scheduled if self.scheduled is not None else self.now

    def ledger(self) -> Ledger | None:
        if not self._ledger_read:
            self._ledger_read = True
            try:
                self._ledger = self.deps.ledger()
            except Exception as exc:
                _logger.warning("proactive: no ledger: %s", type(exc).__name__)
                self._ledger = None
        return self._ledger

    def redact(self, text: str) -> str:
        if self.deps.redact is not None:
            return self.deps.redact(text)
        return guard.redact(text, self.env)

    def plain(self, text: str) -> str:
        """Redacted, then Telegram-plain (decisions 12 and 13)."""
        return telegram_plain(self.redact(text))

    def fit(self, text: str, limit: int) -> str:
        """``plain`` text that keeps to ``limit`` characters (redaction can lengthen it) and
        that Hermes never takes for a silence marker (``silence_safe``)."""
        return silence_safe(briefing.cut_to(self.plain(text), limit), limit)

    def checkpoint(self, stage: str) -> None:
        self.deps.checkpoint(stage)

    def people(self) -> tuple[str, ...]:
        try:
            return tuple(name for name in self.deps.people() if isinstance(name, str))
        except Exception:
            return ()

    def collect(
        self, reads: Mapping[str, Callable[[], object]], parts: Mapping[str, str], cap: float
    ) -> dict[str, object]:
        """The reads of ``_collect``, with every external text field already redacted
        (``redacted``), so that no renderer can cut a secret before the final redaction of
        the whole text sees it."""
        seconds = max(self.budget.take(cap, keep=AFTER_READS_SECONDS), MIN_READ_SECONDS)
        found = _collect(reads, parts, seconds)
        return {name: self.redacted(value) for name, value in found.items()}

    def redacted(self, value: object) -> object:
        """``value`` with the external text of its items redacted (decision 12): the
        renderers shorten subjects, snippets and titles to their length budgets, and a
        secret that such a cut splits would no longer match the redaction of the finished
        text. Lists are redacted item by item; anything else is returned as it is."""
        if isinstance(value, list):
            return [self.redacted(item) for item in value]
        text = self.redact
        if isinstance(value, MailItem):
            return replace(
                value,
                sender=text(value.sender),
                subject=text(value.subject),
                snippet=text(value.snippet),
            )
        if isinstance(value, Event):
            return replace(
                value,
                title=text(value.title),
                location=text(value.location),
                description=text(value.description),
            )
        if isinstance(value, DeadlineItem):
            return replace(value, title=text(value.title), course=text(value.course))
        if isinstance(value, NewsItem):
            return replace(
                value, title=text(value.title), source=text(value.source), url=text(value.url)
            )
        if isinstance(value, Forecast):
            days = tuple(replace(day, condition=text(day.condition)) for day in value.days)
            return replace(value, place=text(value.place), days=days)
        if isinstance(value, SourceFailure):
            return replace(value, reason=text(value.reason))
        return value

    def claim(self, job: str, spec: SlotSpec, on_unconfirmed: OnUnconfirmed = "redeliver") -> Claim:
        """Claim the slot, by default with ``on_unconfirmed="redeliver"``; degraded (deliver
        once) when markers cannot be used or no time is left for the request."""
        seconds = self.budget.take(MARKER_REQUEST_SECONDS, keep=AFTER_READS_SECONDS / 2)
        if seconds < MIN_MARKER_SECONDS:
            return _degraded("no time left for the marker request")
        try:
            slot = slot_name(spec, self.now)
            client = self.deps.markers(seconds)
        except Exception as exc:
            return _degraded(f"marker slot unavailable ({type(exc).__name__})")
        if client is None:
            return _degraded("the marker service cannot be used")
        try:
            answer = client.claim(job, slot, on_unconfirmed=on_unconfirmed)
        except Exception as exc:
            return _degraded(f"marker claim failed ({type(exc).__name__})")
        decision = _text(getattr(answer, "decision", None))
        if decision not in (DECISION_DELIVER, DECISION_SKIP, DECISION_DELIVER_DEGRADED):
            return _degraded("the marker answer could not be used")
        status = _text(getattr(answer, "status", None))
        return Claim(
            decision=decision,
            status=status,
            degraded=getattr(answer, "degraded", False) is True,
            reason=_text(getattr(answer, "reason", None))[:80],
            catch_up=decision == DECISION_DELIVER and status == STATUS_UNCONFIRMED,
            slot=slot,
        )

    def confirm(self, job: str, claim: Claim) -> bool:
        """Write the done marker of a delivered slot (done = handed to Hermes delivery)."""
        if not claim.slot or claim.decision == DECISION_SKIP:
            return False
        seconds = self.budget.take(MARKER_REQUEST_SECONDS)
        if seconds < MIN_MARKER_SECONDS:
            _logger.warning("proactive: %s: no time left to confirm a marker", job)
            return False
        try:
            client = self.deps.markers(seconds)
            answer = None if client is None else client.confirm(job, claim.slot)
        except Exception as exc:
            _logger.warning("proactive: %s: confirm failed: %s", job, type(exc).__name__)
            return False
        return getattr(answer, "ok", False) is True

    def peek(self, job: str, slot: str) -> str:
        """The bucket state of a slot, read without claiming it (the read-only ``peek`` of
        the marker service, ``a3_state.service``): "unclaimed", "exists_done" or
        "exists_unconfirmed". "" when the markers cannot be asked or no time is left, and
        for a claim whose done marker could not be read."""
        seconds = self.budget.take(MARKER_REQUEST_SECONDS, keep=AFTER_READS_SECONDS / 2)
        if seconds < MIN_MARKER_SECONDS:
            return ""
        try:
            client = self.deps.markers(seconds)
            request = getattr(client, "request", None)
            reply = request({"op": "peek", "job": job, "slot": slot}) if callable(request) else None
        except Exception:
            return ""
        if not isinstance(reply, dict) or reply.get("ok") is not True:
            return ""
        status = reply.get("status")
        if status == STATUS_UNCONFIRMED and reply.get("done_known") is False:
            return ""
        return status if isinstance(status, str) and status in PEEK_STATUSES else ""

    def record(self, record: Mapping[str, object]) -> dict[str, object] | None:
        ledger = self.ledger()
        if ledger is None:
            return None
        return ledger.append(STREAM_DELIVERIES, record)

    def superseded(self, kind: str, same_slot: Callable[[Mapping[str, object]], bool]) -> str:
        """The id of the record that a catch-up of this slot replaces, or "".

        That is the newest earlier record of ``kind`` for the same slot when Hermes has no
        outcome for it or only the unknown of a run that did not finish: its attempt wrote
        the record and died before it handed the text over, so the text never left (the
        catch-up exists because the slot's done marker is missing). A newest record with
        any other outcome is replaced by nothing.
        """
        ledger = self.ledger()
        if ledger is None:
            return ""
        try:
            records = ledger.read_between(
                STREAM_DELIVERIES, self.now - RECONCILE_WINDOW, self.now + timedelta(seconds=1)
            )
        except Exception:
            return ""
        outcomes = latest_outcomes(records)
        replaced = superseded_ids(records)
        for record in reversed(records):
            record_id = text_of(record, "id")
            if text_of(record, "kind") != kind or record_id in replaced:
                continue
            if text_of(record, "retry_of") or not same_slot(record):
                continue
            outcome = text_of(outcomes.get(record_id, {}), "outcome")
            return record_id if outcome in ("", OUTCOME_UNKNOWN) else ""
        return ""

    def handed_over(
        self,
        kind: str,
        text: str,
        claim: Claim,
        *,
        extra: Mapping[str, object] | None = None,
        retry_of: str = "",
        trigger: str = "",
        trigger_time: datetime | str | None = None,
        supersedes: str = "",
    ) -> dict[str, object] | None:
        """The deliveries record of a briefing, recap or alert as it is handed over."""
        return self.record(
            {
                "kind": kind,
                "job": self.job,
                "trigger": trigger or self.trigger,
                "execution_id": self.execution_id,
                "channel": DELIVERY_CHANNEL,
                "trigger_time": trigger_time if trigger_time is not None else self.trigger_time,
                "text": text,
                "marker": claim.decision,
                "catch_up": claim.catch_up,
                "retry_of": retry_of,
                "supersedes": supersedes,
                **(extra or {}),
            }
        )


def _skipped(run: _Run, claim: Claim) -> JobOutcome:
    run.result, run.decision = RUN_SKIPPED, claim.decision
    _logger.info("proactive: %s: slot already delivered; nothing sent", run.job)
    return JobOutcome(run.job, run.trigger, SILENT_REPLY, False, marker_decision=claim.decision)


def _delivered(
    run: _Run, text: str, records: Iterable[dict[str, object] | None], decision: str, items: int
) -> JobOutcome:
    run.result, run.decision, run.items = RUN_DELIVERED, decision, items
    stored = tuple(record for record in records if record is not None)
    return JobOutcome(run.job, run.trigger, text, True, stored, decision)


def _daily_spec(run: _Run, job: str) -> SlotSpec:
    """The slot of a scheduled daily run (the local time of day of its schedule), or of the
    execution of a run-now."""
    if run.trigger == TRIGGER_RUN_NOW:
        return SlotSpec("event", f"run-now|{run.execution_id}")
    zone, briefing_time, recap_time = schedule_settings(run.env)
    return SlotSpec("daily", briefing_time if job == BRIEFING_JOB else recap_time, zone)


def catch_up_slot_id(job: str, slot: str) -> str:
    """The identifier of the marker slot that a catch-up of a daily slot claims first.

    A daily slot whose claim has no done marker can be delivered again by two runs: a
    later run of the same job (Hermes runs a restored, still due occurrence) and the
    watcher's sweep of missed slots. Both redeliver on the daily slot, which cannot tell
    them apart, so each also claims this slot without redelivery: of the two only the
    first gets it, and the other skips.
    """
    return f"catch-up|{job}|{slot}"


def _catch_up_turn(run: _Run, job: str, claim: Claim) -> Claim | None:
    """For a catch-up delivery, the claim of its ``catch_up_slot_id``; None otherwise."""
    if not claim.catch_up or not claim.slot:
        return None
    spec = SlotSpec("event", catch_up_slot_id(job, claim.slot))
    return run.claim(job, spec, on_unconfirmed="skip")


def _same_daily_slot(kind: str, trigger_time: datetime) -> Callable[[Mapping[str, object]], bool]:
    """Whether a record is a scheduled delivery of ``kind`` for this scheduled instant."""
    stamp = utc_text(trigger_time)

    def matches(record: Mapping[str, object]) -> bool:
        return (
            text_of(record, "kind") == kind
            and text_of(record, "trigger") == TRIGGER_SCHEDULE
            and text_of(record, "trigger_time") == stamp
        )

    return matches


def _briefing_text(run: _Run, limit: int) -> str:
    """Read the briefing's upstreams and render it for the local day of the run, in at
    most ``limit`` characters, redacted and Telegram-plain."""
    config = briefing.BriefingConfig.from_env(run.env)
    for problem in config.problems:
        _report_once(problem)
    sources = run.deps.sources
    local = briefing.LocalDay.of(run.now, config.tz)
    start, end = local.midnight(), local.midnight(1)
    reads: dict[str, Callable[[], object]] = {
        "events": lambda: sources.events(start, end),
        "mail": lambda: sources.mail(BRIEFING_MAIL_QUERY, BRIEFING_MAIL_LIMIT),
        "forecast": lambda: sources.forecast(config.location, FORECAST_DAYS),
    }
    if config.deadlines_enabled:
        reads["deadlines"] = lambda: sources.deadlines(run.now, config.deadline_days)
    if config.news_enabled:
        query = _setting(run.env, NEWS_QUERY_ENV) or DEFAULT_NEWS_QUERY
        reads["news"] = lambda: sources.news(query, NEWS_LIMIT)
    parts = {
        "events": "calendar",
        "mail": "mail",
        "forecast": "weather",
        "deadlines": "deadlines",
        "news": "news",
    }
    found = run.collect(reads, parts, READ_SECONDS)
    forecast = found["forecast"]
    inputs = briefing.BriefingInputs(
        events=_list_of(found["events"], "calendar"),
        mail=_list_of(found["mail"], "mail"),
        forecast=(
            forecast
            if isinstance(forecast, Forecast | SourceFailure)
            else SourceFailure("weather", "the answer could not be used")
        ),
        deadlines=_list_of(found["deadlines"], "deadlines") if "deadlines" in found else None,
        news=_list_of(found["news"], "news") if "news" in found else None,
    )
    body = briefing.render_briefing(inputs, run.now, config, limit=limit)
    return run.fit(body, limit)


def _taken_occurrence(run: _Run, job: str) -> Claim | None:
    """For a run-now: the claim of today's scheduled slot when this run takes its place.

    Hermes lets a run-now fire replace a scheduled occurrence that is due but not yet run
    (between the slot and the next tick, or while a catch-up waits after a restart): the
    fire carries no scheduled instant, and the occurrence is not run any more
    (cron/jobs.py:2751-2752, cron/extra_fire.py:38-46 in v0.22.7). When the slot's time is
    past by less than the daily grace and the slot has no claim at all (the read-only
    peek), the run-now claims it too and confirms it with its own delivery, so the day is
    accounted for and a later fire of that slot skips. None in every other case.
    """
    if run.trigger != TRIGGER_RUN_NOW:
        return None
    try:
        zone, briefing_time, recap_time = schedule_settings(run.env)
        spec = SlotSpec("daily", briefing_time if job == BRIEFING_JOB else recap_time, zone)
        slot = slot_name(spec, run.now)
        if run.now - _slot_instant(slot, zone) >= DAILY_GRACE:
            return None
    except Exception:
        return None
    if run.peek(job, slot) != STATUS_UNCLAIMED:
        return None
    claim = run.claim(job, spec, on_unconfirmed="skip")
    if claim.decision != DECISION_DELIVER or claim.catch_up:
        return None
    run.taken_slot = claim.slot
    return claim


def _briefing_job(run: _Run) -> JobOutcome:
    claim = run.claim(BRIEFING_JOB, _daily_spec(run, BRIEFING_JOB))
    run.checkpoint("claimed")
    if claim.decision == DECISION_SKIP:
        return _skipped(run, claim)
    turn = _catch_up_turn(run, BRIEFING_JOB, claim)
    if turn is not None and turn.decision == DECISION_SKIP:
        return _skipped(run, turn)
    taken = _taken_occurrence(run, BRIEFING_JOB)
    prefix = CATCH_UP_PREFIX if claim.catch_up else ""
    text = prefix + _briefing_text(run, BRIEFING_MAX_CHARS - len(prefix))
    run.catch_up = claim.catch_up
    run.checkpoint("rendered")
    supersedes = ""
    if claim.catch_up and run.scheduled is not None:
        supersedes = run.superseded(KIND_BRIEFING, _same_daily_slot(KIND_BRIEFING, run.scheduled))
    stored = run.handed_over(KIND_BRIEFING, text, claim, supersedes=supersedes)
    run.checkpoint("recorded")
    run.confirm(BRIEFING_JOB, claim)
    for extra in (turn, taken):
        if extra is not None:
            run.confirm(BRIEFING_JOB, extra)
    run.checkpoint("confirmed")
    return _delivered(run, text, [stored], claim.decision, 1)


def _ledger_part(
    ledger: Ledger | None, stream: str, day: date, part: str
) -> list[dict[str, object]] | SourceFailure:
    """The records of a local day, or the failure that names the ledger (decision 5: an
    unreadable ledger is never shown as an empty day)."""
    if ledger is None:
        return SourceFailure(part, LEDGER_MISSING)
    before = ledger.read_failures
    try:
        records = ledger.read_local_day(stream, day)
    except Exception as exc:
        return SourceFailure(part, f"{LEDGER_UNREADABLE} ({type(exc).__name__})")
    if ledger.read_failures > before:
        return SourceFailure(part, LEDGER_UNREADABLE)
    return records


def _last_recap_time(
    deliveries: list[dict[str, object]] | SourceFailure, now: datetime
) -> datetime | None:
    """When an earlier recap of the day was delivered, if one was."""
    if isinstance(deliveries, SourceFailure):
        return None
    outcomes = latest_outcomes(deliveries)
    times = [
        moment
        for record in deliveries
        if text_of(record, "kind") == KIND_RECAP
        and text_of(outcomes.get(text_of(record, "id"), {}), "outcome") == OUTCOME_DELIVERED
        and (moment := parse_utc(outcomes[text_of(record, "id")].get("delivery_time"))) is not None
        and moment <= now
    ]
    return max(times) if times else None


def _recap_text(run: _Run, clock: datetime, limit: int) -> str:
    """Read the recap's upstreams and ledgers and render the recap of the local day of
    ``clock``, in at most ``limit`` characters, redacted and Telegram-plain."""
    config = recap.RecapConfig.from_env(run.env)
    for problem in config.problems:
        _report_once(problem)
    sources = run.deps.sources
    local = briefing.LocalDay.of(clock, config.tz)
    start, end = local.midnight(1), local.midnight(2)
    reads: dict[str, Callable[[], object]] = {
        "tomorrow": lambda: sources.events(start, end),
        "deadlines": lambda: sources.deadlines(clock, config.deadline_days),
        "drafts": lambda: sources.mail(DRAFTS_QUERY, DRAFTS_LIMIT),
        "approvals": sources.pending_approvals,
    }
    parts = {
        "tomorrow": "calendar",
        "deadlines": "deadlines",
        "drafts": "drafts",
        "approvals": "approvals",
    }
    found = run.collect(reads, parts, READ_SECONDS)
    ledger = run.ledger()
    if ledger is not None and run.budget.left() > AFTER_READS_SECONDS:
        reconcile(ledger, run.deps.hermes_home, run.now)
    activity = _ledger_part(ledger, STREAM_ACTIVITY, local.day, "activity")
    deliveries = _ledger_part(ledger, STREAM_DELIVERIES, local.day, "deliveries")
    inputs = recap.RecapInputs(
        activity=activity,
        deliveries=deliveries,
        since_last_recap=_last_recap_time(deliveries, clock),
        tomorrow_events=_list_of(found["tomorrow"], "calendar"),
        deadlines=_list_of(found["deadlines"], "deadlines"),
        drafts=_list_of(found["drafts"], "drafts"),
        pending_approvals=_count_of(found["approvals"], "approvals"),
    )
    body = recap.render_recap(inputs, clock, config, limit=limit)
    return run.fit(body, limit)


def _recap_job(run: _Run) -> JobOutcome:
    claim = run.claim(RECAP_JOB, _daily_spec(run, RECAP_JOB))
    run.checkpoint("claimed")
    if claim.decision == DECISION_SKIP:
        return _skipped(run, claim)
    turn = _catch_up_turn(run, RECAP_JOB, claim)
    if turn is not None and turn.decision == DECISION_SKIP:
        return _skipped(run, turn)
    taken = _taken_occurrence(run, RECAP_JOB)
    prefix = CATCH_UP_PREFIX if claim.catch_up else ""
    # The recap describes the day of its trigger: the scheduled instant of a scheduled run
    # (a recap scheduled just before midnight that Hermes starts after it is still that
    # day's recap), the start of a run-now (``trigger_time``).
    text = prefix + _recap_text(run, run.trigger_time, RECAP_MAX_CHARS - len(prefix))
    run.catch_up = claim.catch_up
    run.checkpoint("rendered")
    supersedes = ""
    if claim.catch_up and run.scheduled is not None:
        supersedes = run.superseded(KIND_RECAP, _same_daily_slot(KIND_RECAP, run.scheduled))
    stored = run.handed_over(KIND_RECAP, text, claim, supersedes=supersedes)
    run.checkpoint("recorded")
    run.confirm(RECAP_JOB, claim)
    for extra in (turn, taken):
        if extra is not None:
            run.confirm(RECAP_JOB, extra)
    run.checkpoint("confirmed")
    return _delivered(run, text, [stored], claim.decision, 1)


def _meeting_soon(events: object, now: datetime, config: watcher.WatcherConfig) -> bool:
    """True when a busy timed event is in progress or starts within the lead time plus a
    margin: only then can a meeting alert of this poll use recent mail as context."""
    if not isinstance(events, list):
        return False
    horizon = now + config.lead + MEETING_MARGIN
    return any(
        isinstance(event, Event)
        and event.busy
        and not event.all_day
        and event.start <= horizon
        and event.end > now
        for event in events
    )


def _strip_catch_up(text: str) -> str:
    return text[len(CATCH_UP_PREFIX) :] if text.startswith(CATCH_UP_PREFIX) else text


def _resend_text(run: _Run, original: Mapping[str, object], limit: int) -> str:
    """The text of a resend: the first text, without its catch-up mark, after a prefix that
    names when it was first tried. The timing phrase of a lead alert ("in 20 min") is
    computed again for this run (T-PRO-11)."""
    first = parse_utc(original.get("ts"))
    clock = first.astimezone(run.tz).strftime("%H:%M") if first else "earlier"
    prefix = RESEND_PREFIX.format(clock=clock)
    text = _strip_catch_up(text_of(original, "text"))
    start = parse_utc(original.get("when"))
    if text_of(original, "alert_kind") in LEAD_ALERT_KINDS and start is not None:
        text = watcher.retimed_lead_line(text, start, run.now)
    return prefix + briefing.cut_to(text, max(0, limit - len(prefix)))


@dataclass
class _Item:
    """One delivery of a watcher run with its claim and what its record holds.

    ``kind`` is the deliveries kind: an alert or a new event of the poll, an alert sent
    again, or a briefing or recap sent again after its delivery failed.
    """

    claim: Claim
    kind: str
    text: str = ""
    fields: dict[str, object] = field(default_factory=dict)
    retry_of: str = ""
    trigger: str = ""
    trigger_time: datetime | str | None = None
    alert: watcher.Alert | None = None
    new_event: watcher.NewEvent | None = None
    # The record that a catch-up of this item replaces (``_Run.superseded``).
    supersedes: str = ""
    # The (job, claim) pairs to confirm once the record is written; empty means the item's
    # own claim under the watcher job.
    confirms: tuple[tuple[str, Claim], ...] = ()

    def confirmations(self) -> tuple[tuple[str, Claim], ...]:
        return self.confirms or ((WATCHER_JOB, self.claim),)


def _clean_alert(run: _Run, alert: watcher.Alert, catch_up: bool) -> watcher.Alert:
    """The alert as it is shown and stored: redacted, Telegram-plain, a catch-up marked."""
    prefix = CATCH_UP_PREFIX if catch_up else ""
    return replace(
        alert,
        text=prefix + run.plain(alert.text),
        title=run.plain(alert.title),
        context=tuple(run.plain(line) for line in alert.context),
        offer=run.plain(alert.offer),
    )


def _alert_item(run: _Run, alert: watcher.Alert, claim: Claim, **extra: Any) -> _Item:
    cleaned = _clean_alert(run, alert, claim.catch_up)
    fields = {key: value for key, value in cleaned.ledger_fields().items() if key != "text"}
    return _Item(claim, KIND_ALERT, cleaned.text, fields, alert=cleaned, **extra)


def _same_alert_slot(slot_id: str) -> Callable[[Mapping[str, object]], bool]:
    """Whether a record is an alert of the marker slot ``slot_id`` (``alert_slot_id``)."""

    def matches(record: Mapping[str, object]) -> bool:
        kind, key = text_of(record, "alert_kind"), text_of(record, "event_key")
        return alert_slot_id(kind, key) == slot_id

    return matches


def _same_new_event(event_key: str) -> Callable[[Mapping[str, object]], bool]:
    def matches(record: Mapping[str, object]) -> bool:
        return text_of(record, "event_key") == event_key

    return matches


def alert_slot_id(alert_kind: str, event_key: str) -> str:
    """The identifier of the marker slot of a watcher alert or new event (decision 8).

    ``alert|<alert_kind>|<event_key>``, except that both lead alerts of an event,
    ``meeting`` and ``catch_up``, share ``alert|lead|<event_key>``: which of the two a poll
    gives depends only on what the watcher state remembers (a key the state does not know,
    or a meeting already under way, gives a catch-up), so a lost or restored state would
    otherwise claim a free slot and alert the same meeting twice. The record keeps the
    kind. "new_event" stands for the kind of a new event.
    """
    kind = LEAD_SLOT_KIND if alert_kind in LEAD_ALERT_KINDS else alert_kind
    return f"alert|{kind}|{event_key}"


def _claim_items(run: _Run, result: watcher.PollResult, retries: Sequence[Retry]) -> list[_Item]:
    """Claim the slot of every alert, alert resend and new event; keep what is to deliver.

    The slot of an alert or new event is ``event_slot(alert_slot_id(kind, event_key))``
    (decision 8). ``event_slot`` hashes the identifier, so every key the watcher makes
    fits the slot rules of ``a3_state.markers``; the key itself is kept in the record. The
    slot of a resend is ``event_slot("retry|<record id>|<attempt>")``. A slot already done
    is left out.
    """
    items: list[_Item] = []
    for alert in result.alerts:
        slot_id = alert_slot_id(alert.alert_kind, alert.event_key)
        claim = run.claim(WATCHER_JOB, SlotSpec("event", slot_id))
        if claim.decision != DECISION_SKIP:
            replaced = ""
            if claim.catch_up:
                replaced = run.superseded(KIND_ALERT, _same_alert_slot(slot_id))
            items.append(_alert_item(run, alert, claim, supersedes=replaced))
    for retry in retries:
        original = retry.original
        if text_of(original, "kind") != KIND_ALERT:
            continue
        spec = SlotSpec("event", f"retry|{text_of(original, 'id')}|{retry.attempt}")
        claim = run.claim(WATCHER_JOB, spec)
        if claim.decision == DECISION_SKIP:
            continue
        resent = watcher.Alert(
            alert_kind="retry",
            event_key=text_of(original, "event_key"),
            title=text_of(original, "title"),
            when=parse_utc(original.get("when")),
            text=_resend_text(run, original, ALERT_MAX_CHARS - len(CATCH_UP_PREFIX)),
        )
        items.append(
            _alert_item(
                run,
                resent,
                claim,
                retry_of=text_of(original, "id"),
                trigger=text_of(original, "trigger"),
                trigger_time=text_of(original, "trigger_time") or None,
            )
        )
    for new_event in result.new_events:
        spec = SlotSpec("event", alert_slot_id(KIND_NEW_EVENT, new_event.event_key))
        claim = run.claim(WATCHER_JOB, spec)
        if claim.decision == DECISION_SKIP:
            continue
        prefix = CATCH_UP_PREFIX if claim.catch_up else ""
        cleaned = replace(
            new_event, text=prefix + run.plain(new_event.text), title=run.plain(new_event.title)
        )
        fields = cleaned.ledger_fields()
        replaced = ""
        if claim.catch_up:
            replaced = run.superseded(KIND_NEW_EVENT, _same_new_event(new_event.event_key))
        items.append(
            _Item(
                claim, KIND_NEW_EVENT, cleaned.text, fields, new_event=cleaned, supersedes=replaced
            )
        )
    return items


def _resend_item(run: _Run, retries: Sequence[Retry]) -> _Item | None:
    """The first briefing or recap whose delivery failed and whose resend slot is free."""
    for retry in retries:
        original = retry.original
        kind = text_of(original, "kind")
        if kind not in (KIND_BRIEFING, KIND_RECAP):
            continue
        spec = SlotSpec("event", f"retry|{text_of(original, 'id')}|{retry.attempt}")
        claim = run.claim(WATCHER_JOB, spec)
        if claim.decision == DECISION_SKIP:
            continue
        prefix = CATCH_UP_PREFIX if claim.catch_up else ""
        limit = (BRIEFING_MAX_CHARS if kind == KIND_BRIEFING else RECAP_MAX_CHARS) - len(prefix)
        text = prefix + run.fit(_resend_text(run, original, limit), limit)
        return _Item(
            claim,
            kind,
            text,
            retry_of=text_of(original, "id"),
            trigger=text_of(original, "trigger"),
            trigger_time=text_of(original, "trigger_time") or None,
        )
    return None


# --- Missed daily slots (the briefing or recap of a run that died) -------------------------

SWEEP_STATE_FILE = "daily-sweep.json"
SWEEP_STATE_VERSION = 1
# A daily slot is looked at once its scheduled time is this far past: more than the 30 s
# that Hermes gives the hook plus the up to 60 s phase of its tick.
SWEEP_AFTER = timedelta(minutes=3)
# A claim without a done marker counts as a dead run only after an earlier poll saw it so
# this long before: a run in flight has finished or died by then (Hermes abandons a hook
# after 30 s), so the sweep never repeats a delivery that is still being made.
SWEEP_CONFIRM_AFTER = timedelta(minutes=2)
SWEEP_MEMORY = timedelta(days=2)
_SLOT_FORMAT = "%Y-%m-%dT%H-%M"


def sweep_state_path(env: Mapping[str, str]) -> Path | None:
    """``<data dir>/daily-sweep.json``: the daily slots the sweep has seen, beside the
    ledgers (in the snapshot set)."""
    root = data_dir(env)
    return None if root is None else root / SWEEP_STATE_FILE


def _load_sweep(path: Path) -> dict[str, dict[str, object]]:
    """The sweep's notes by "<job>|<slot>": ``seen`` (when a claim without a done marker
    was first seen, UTC) and ``done`` (the slot needs nothing more). Empty when missing or
    unusable: the sweep then only waits one more poll."""
    try:
        raw = json.loads(_read_regular_file(path, MAX_STATE_BYTES).decode("utf-8", "replace"))
    except (OSError, ValueError, RecursionError):
        return {}
    usable = isinstance(raw, dict) and raw.get("v") == SWEEP_STATE_VERSION
    slots = raw.get("slots") if usable else None
    notes: dict[str, dict[str, object]] = {}
    for key, entry in slots.items() if isinstance(slots, dict) else ():
        if isinstance(key, str) and len(key) <= 200 and isinstance(entry, dict):
            seen = entry.get("seen")
            notes[key] = {
                "seen": seen if parse_utc(seen) is not None else "",
                "done": entry.get("done") is True,
            }
    return notes


def _save_text(path: Path, text: str) -> bool:
    """Write ASCII text through a private temporary file and an atomic rename; False when
    that failed. A short write fails the save."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        path.parent.mkdir(mode=DIRECTORY_MODE, parents=True, exist_ok=True)
        data = text.encode("ascii")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(temporary, flags, FILE_MODE)
        try:
            if os.write(fd, data) != len(data):
                raise OSError("short write")
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temporary, path)
        return True
    except (OSError, ValueError) as exc:
        _report_once(f"{path.name} could not be saved ({type(exc).__name__})")
        try:
            os.unlink(temporary)
        except OSError:
            pass
        return False


def _slot_instant(slot: str, zone: str) -> datetime:
    """The scheduled instant of a daily slot name (``a3_state.markers.daily_slot``)."""
    return datetime.strptime(slot, _SLOT_FORMAT).replace(tzinfo=ZoneInfo(zone))


def _hand_over_state(run: _Run, kind: str, scheduled: datetime) -> tuple[bool | None, str]:
    """Whether the run of a daily slot died before it handed its text over.

    (True, "") when no record of the slot exists: it died before writing one. (True, id)
    when its record exists and Hermes recorded that run as not finished: the text never
    left. (False, "") when Hermes settled the run otherwise (delivered, failed, which the
    resends handle, suppressed, not configured, or unknown for another reason): the text
    was handed over and is never repeated. (None, "") while that cannot be told yet: no
    ledger, an unreadable one, or a run Hermes has not settled.
    """
    ledger = run.ledger()
    if ledger is None:
        return None, ""
    before = ledger.read_failures
    records = ledger.read_between(
        STREAM_DELIVERIES, scheduled - SWEEP_AFTER, run.now + timedelta(seconds=1)
    )
    if ledger.read_failures > before:
        return None, ""
    same = _same_daily_slot(kind, scheduled)
    replaced = superseded_ids(records)
    found = [
        record
        for record in records
        if same(record)
        and not text_of(record, "retry_of")
        and text_of(record, "id") not in replaced
    ]
    if not found:
        return True, ""
    newest = text_of(found[-1], "id")
    outcome = latest_outcomes(records).get(newest, {})
    if text_of(outcome, "outcome") in ("", OUTCOME_QUEUED):
        return None, ""
    if text_of(outcome, "outcome") == OUTCOME_UNKNOWN and text_of(outcome, "error") == (
        _ABNORMAL_ERROR
    ):
        return True, newest
    return False, ""


def _missed_daily(run: _Run, deliver: bool) -> _Item | None:
    """The sweep of missed daily slots: a catch-up of today's briefing or recap whose run
    died between its marker claim and the hand-over, or None.

    Hermes never runs such an occurrence again: its tick saves the move to the next
    occurrence before the run starts, and its recovery marks an abandoned run unknown
    without a retry (cron/scheduler_tick.py:62-67, cron/scheduler.py:4296 in v0.22.7). So
    every watcher poll looks at the daily slots whose time is ``SWEEP_AFTER`` to
    ``RETRY_WINDOW`` past. A slot whose claim has no done marker (the marker service's
    read-only peek), that an earlier poll saw so ``SWEEP_CONFIRM_AFTER`` before, and whose
    run died before the hand-over (``_hand_over_state``) is rendered again now. It is
    delivered as a catch-up on its own (``deliver`` is False while this poll has alerts or
    new events; the notes still advance), after the claim of its ``catch_up_slot_id``,
    and both slots are confirmed. Never raises.
    """
    path = sweep_state_path(run.env)
    if path is None:
        return None
    try:
        notes = _load_sweep(path)
        before = json.dumps(notes, sort_keys=True)
        found = _sweep(run, notes, deliver)
        cutoff = run.now - SWEEP_MEMORY
        for key in [key for key, note in notes.items() if _note_time(key, note) < cutoff]:
            del notes[key]
        if json.dumps(notes, sort_keys=True) != before:
            state = {"v": SWEEP_STATE_VERSION, "slots": notes}
            _save_text(path, json.dumps(state, ensure_ascii=True, sort_keys=True))
        return found
    except Exception as exc:
        _logger.warning("proactive: the sweep of missed slots failed: %s", type(exc).__name__)
        return None


def _note_time(key: str, note: Mapping[str, object]) -> datetime:
    """When a note can be forgotten: its first sighting, else the slot's own day."""
    seen = parse_utc(note.get("seen"))
    if seen is not None:
        return seen
    try:
        return datetime.strptime(key.rpartition("|")[2], _SLOT_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)


def _sweep(run: _Run, notes: dict[str, dict[str, object]], deliver: bool) -> _Item | None:
    zone, briefing_time, recap_time = schedule_settings(run.env)
    found: _Item | None = None
    for job, clock, kind in (
        (BRIEFING_JOB, briefing_time, KIND_BRIEFING),
        (RECAP_JOB, recap_time, KIND_RECAP),
    ):
        slot = slot_name(SlotSpec("daily", clock, zone), run.now)
        scheduled = _slot_instant(slot, zone)
        key = f"{job}|{slot}"
        note = notes.setdefault(key, {"seen": "", "done": False})
        if note.get("done") is True or not (
            scheduled + SWEEP_AFTER <= run.now < scheduled + RETRY_WINDOW
        ):
            continue
        status = run.peek(job, slot)
        if status == STATUS_DONE:
            note["done"] = True
            continue
        if status != STATUS_UNCONFIRMED:
            continue  # not run yet (Hermes catches it up itself), or markers not answering
        seen = parse_utc(note.get("seen"))
        if seen is None:
            note["seen"] = utc_text(run.now)
            continue
        if run.now - seen < SWEEP_CONFIRM_AFTER or not deliver or found is not None:
            continue
        died, replaced = _hand_over_state(run, kind, scheduled)
        if died is None:
            continue
        if not died:
            note["done"] = True
            continue
        if run.budget.left() <= AFTER_READS_SECONDS + READ_SECONDS / 2:
            continue  # too little time for the reads of this poll; the next poll does it
        turn = run.claim(job, SlotSpec("event", catch_up_slot_id(job, slot)), "skip")
        if turn.decision == DECISION_SKIP:
            note["done"] = True  # another catch-up of this slot was made or is being made
            continue
        if turn.decision != DECISION_DELIVER:
            continue  # the markers cannot arbitrate now; the next poll tries again
        found = _catch_up_item(run, job, kind, slot, scheduled, turn, replaced)
        note["done"] = True
    return found


def _catch_up_item(
    run: _Run, job: str, kind: str, slot: str, scheduled: datetime, turn: Claim, replaced: str
) -> _Item:
    """The catch-up of a missed daily slot, rendered now: a briefing for the day of this
    run, a recap of the day of its scheduled instant. Its record says trigger "schedule"
    with the scheduled instant, ``catch_up`` and the record it replaces, if any."""
    prefix = CATCH_UP_PREFIX
    if kind == KIND_BRIEFING:
        body = _briefing_text(run, BRIEFING_MAX_CHARS - len(prefix))
    else:
        body = _recap_text(run, scheduled, RECAP_MAX_CHARS - len(prefix))
    claim = replace(turn, catch_up=True)
    daily = Claim(DECISION_DELIVER, STATUS_UNCONFIRMED, False, catch_up=True, slot=slot)
    _logger.info("proactive: %s: catch-up of the missed slot %s", job, slot)
    return _Item(
        claim,
        kind,
        prefix + body,
        trigger=TRIGGER_SCHEDULE,
        trigger_time=scheduled,
        supersedes=replaced,
        confirms=((job, turn), (job, daily)),
    )


def _watcher_text(
    run: _Run, items: list[_Item], retries: Sequence[Retry], config: watcher.WatcherConfig
) -> tuple[str, list[_Item]]:
    """The message of the run and the items it delivers: the alerts and new events in one
    message; when there are none, the catch-up of a missed briefing or recap
    (``_missed_daily``) or one briefing or recap sent again after a failed delivery, on its
    own (each is as long as a whole message); else ``SILENT_REPLY``."""
    alerts = [item.alert for item in items if item.alert is not None]
    new_events = [item.new_event for item in items if item.new_event is not None]
    missed = _missed_daily(run, deliver=not (alerts or new_events))
    if alerts or new_events:
        message = watcher.render_alert_message(alerts, new_events, run.now, config)
        if message == SILENT_REPLY:
            return SILENT_REPLY, []
        return run.fit(message, ALERT_MAX_CHARS), items
    if missed is not None:
        return missed.text, [missed]
    resend = _resend_item(run, retries)
    if resend is not None:
        return resend.text, [resend]
    return SILENT_REPLY, []


def _watcher_records(run: _Run, items: Sequence[_Item], text: str) -> list[dict[str, object]]:
    """One deliveries record per delivered item, written before the markers are confirmed.

    ``text`` is the message as handed over. An alert or new event whose line it does not
    show (the message counted it to keep to 1,500 characters) is recorded with ``shown``
    False: its record keeps the line it would have had, and the ledger tools say that it
    is listed in the ledger only (T-PRO-10: the ledger stores the delivered text).
    """
    lines = set(text.splitlines())
    stored: list[dict[str, object] | None] = []
    for item in items:
        shown = f"- {item.text}" in lines
        if item.kind == KIND_NEW_EVENT:
            stored.append(
                run.record(
                    {
                        "kind": KIND_NEW_EVENT,
                        "job": run.job,
                        "trigger": run.trigger,
                        "execution_id": run.execution_id,
                        "channel": DELIVERY_CHANNEL,
                        "trigger_time": run.trigger_time,
                        **item.fields,
                        "text": item.text,
                        "shown": shown,
                        "supersedes": item.supersedes,
                    }
                )
            )
            continue
        extra = {**item.fields, "shown": shown} if item.kind == KIND_ALERT else item.fields
        stored.append(
            run.handed_over(
                item.kind,
                item.text,
                item.claim,
                extra=extra,
                retry_of=item.retry_of,
                trigger=item.trigger,
                trigger_time=item.trigger_time,
                supersedes=item.supersedes,
            )
        )
    return [record for record in stored if record is not None]


def _watcher_job(run: _Run) -> JobOutcome:
    config = watcher.WatcherConfig.from_env(run.env)
    sources = run.deps.sources
    deadlines_on = _switch(run.env, DEADLINES_SWITCH_ENV, True)
    state_path = watcher_state_path(run.env)
    state = load_watcher_state(state_path) if state_path is not None else None
    start, end = run.now, run.now + timedelta(hours=config.horizon_hours)
    reads: dict[str, Callable[[], object]] = {
        "events": lambda: sources.events(start, end),
        "mail": lambda: sources.mail(WATCHER_MAIL_QUERY, WATCHER_MAIL_LIMIT),
    }
    if deadlines_on:
        reads["deadlines"] = lambda: sources.deadlines(run.now, 0)
    parts = {"events": "calendar", "mail": "mail", "deadlines": "deadlines", "recent": "mail"}
    found = run.collect(reads, parts, READ_SECONDS)
    recent: object = []
    if _meeting_soon(found["events"], run.now, config):
        # A second wait, made only when a meeting of this poll could alert and use the
        # recent mail as its context (the 25 reads are not made at every poll).
        more = run.collect(
            {"recent": lambda: sources.mail(RECENT_MAIL_QUERY, RECENT_MAIL_LIMIT)},
            parts,
            READ_SECONDS / 2,
        )
        recent = more["recent"]
    data = watcher.WatcherInput(
        events=_list_of(found["events"], "calendar"),
        mail=_list_of(found["mail"], "mail"),
        recent_mail=_list_of(recent, "mail"),
        deadlines=_list_of(found["deadlines"], "deadlines") if deadlines_on else None,
        profile_people=run.people(),
    )
    result = watcher.poll(state, data, run.now, config)
    if result.error:
        _logger.warning("proactive: watcher: %s", result.error[:300])
    ledger = run.ledger()
    retries: list[Retry] = []
    if ledger is not None and run.budget.left() > AFTER_READS_SECONDS:
        reconcile(ledger, run.deps.hermes_home, run.now)
        retries = retry_candidates(ledger, run.now)
    claimed = _claim_items(run, result, retries)
    run.checkpoint("claimed")
    text, items = _watcher_text(run, claimed, retries, config)
    run.catch_up = any(item.claim.catch_up for item in items)
    run.checkpoint("rendered")
    records = _watcher_records(run, items, text)
    run.checkpoint("recorded")
    for item in items:
        for job, claim in item.confirmations():
            run.confirm(job, claim)
    if result.changed and state_path is not None:
        if run.budget.left() > 0:
            save_watcher_state(state_path, result.state)
        else:
            # Past the run's budget Hermes may already have abandoned this hook and handed
            # the turn to a model, and the confirmations above were skipped: the state is
            # not saved either, so the next poll finds these items again (a catch-up).
            _logger.warning("proactive: watcher: no time left; the state was not saved")
    run.checkpoint("confirmed")
    if text == SILENT_REPLY:
        found_items = len(result.alerts) + len(result.new_events)
        run.result = RUN_SKIPPED if found_items else RUN_SILENT
        return JobOutcome(run.job, run.trigger, SILENT_REPLY, False, tuple(records))
    decision = items[0].claim.decision if items else ""
    return _delivered(run, text, records, decision, len(items))


# --- The job function, its record and its log line ----------------------------------------


def failure_text(job: str) -> str:
    """The short visible notice of a briefing or recap that could not be prepared. A whole
    sentence of more than 24 characters, so that Hermes adds no explanation to it."""
    name = "briefing" if job == BRIEFING_JOB else "recap"
    return f"The {name} could not be prepared this time; the reason is in the assistant's log."


def run_job(execution: object, deps: ProactiveDeps) -> JobOutcome:
    """THE single job function of scheduled and run-now runs (T-PRO-07).

    ``execution`` is the Hermes ``CronExecution`` (``job_name``, ``execution_id``,
    ``source``, ``scheduled_instant``): ``trigger`` is ``run_now`` when
    ``scheduled_instant`` is None, else ``schedule``. Dispatches on the job name, writes
    the ``job_run`` record and the log line, and never raises: an unexpected error gives
    ``failure_text`` for a briefing or recap and ``SILENT_REPLY`` for the watcher.
    """
    run = _Run(execution, deps)
    try:
        if run.job == BRIEFING_JOB:
            outcome = _briefing_job(run)
        elif run.job == RECAP_JOB:
            outcome = _recap_job(run)
        elif run.job == WATCHER_JOB:
            outcome = _watcher_job(run)
        else:
            run.result = RUN_SKIPPED
            outcome = JobOutcome(run.job, run.trigger, SILENT_REPLY, False, error="not proactive")
    except Exception as exc:
        _logger.warning("proactive: %s failed: %s", run.job or "job", type(exc).__name__)
        run.result = RUN_ERROR
        text = SILENT_REPLY if run.job == WATCHER_JOB else failure_text(run.job)
        outcome = JobOutcome(
            run.job, run.trigger, text, text != SILENT_REPLY, error=type(exc).__name__
        )
    _finish(run, outcome)
    return outcome


# The qualified name of the one job function, logged with every run (decision 14b): the same
# for scheduled and run-now runs. Taken from the function object when the module loads.
JOB_FUNCTION = _function_name(run_job)


def _finish(run: _Run, outcome: JobOutcome) -> None:
    """The ``job_run`` record (source "cron", trigger, operator path) and the JSON log line
    of the run (T-PRO-06, T-PRO-07). Never raises."""
    try:
        ledger = run.ledger()
        if ledger is not None:
            ledger.append(
                STREAM_ACTIVITY,
                {
                    "kind": KIND_JOB_RUN,
                    "job": run.job,
                    "trigger": run.trigger,
                    "execution_id": run.execution_id,
                    "source": JOB_SOURCE,
                    "operator_path": run.operator_path,
                    "outcome": run.result,
                    "items": run.items,
                },
            )
    except Exception as exc:
        _logger.warning("proactive: the job_run record failed: %s", type(exc).__name__)
    try:
        line = {
            "ts": utc_text(_aware(run.deps.clock())),
            "component": COMPONENT,
            "kind": LOG_KIND,
            "job": run.job,
            "source": JOB_SOURCE,
            "trigger": run.trigger,
            "operatorPath": run.operator_path,
            "executionId": run.execution_id,
            "outcome": run.result,
            "items": run.items,
            "markerDecision": outcome.marker_decision,
            "catchUp": run.catch_up,
            "takenSlot": run.taken_slot,
            "error": outcome.error,
            "latencyMs": max(0, round((run.deps.monotonic() - run.started) * 1000)),
            "function": JOB_FUNCTION,
        }
        run.deps.log(json.dumps(line, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
    except Exception as exc:
        _logger.warning("proactive: the log line failed: %s", type(exc).__name__)


# --- The plugin hook and the registration -------------------------------------------------


DepsSource = ProactiveDeps | Callable[[], ProactiveDeps]


def _current_execution(ctx: Any) -> object | None:
    """The cron execution of this turn, from the plugin context; None in a chat turn, in a
    delegated child, and with a context that cannot tell."""
    method = getattr(ctx, "current_cron_execution", None)
    if not callable(method):
        return None
    try:
        execution: object | None = method()
    except Exception:
        return None
    return execution


def make_pre_llm_call_hook(ctx: Any, deps: DepsSource) -> Callable[..., dict[str, str] | None]:
    """The ``pre_llm_call`` hook of the proactive jobs.

    It returns None outside a proactive cron run (no execution identity, a job name that is
    not one of ``PROACTIVE_JOBS``, a platform other than cron) and
    ``{"action": "block", "message": text}`` inside one, with the text of ``run_job``.
    ``deps`` is a ``ProactiveDeps`` or a factory that builds one per run. It never raises.
    """

    def pre_llm_call(*args: object, **kwargs: object) -> dict[str, str] | None:
        execution = _current_execution(ctx)
        if execution is None:
            return None
        job = _text(getattr(execution, "job_name", None))
        if job not in PROACTIVE_JOBS:
            return None
        platform = kwargs.get("platform")
        if isinstance(platform, str) and platform not in ("", JOB_SOURCE):
            return None
        try:
            run_deps = deps if isinstance(deps, ProactiveDeps) else deps()
            text = run_job(execution, run_deps).text
        except Exception as exc:
            _logger.warning("proactive: %s hook failed: %s", job, type(exc).__name__)
            text = SILENT_REPLY if job == WATCHER_JOB else failure_text(job)
        return {"action": "block", "message": text}

    return pre_llm_call


def register_hooks(
    ctx: Any,
    *,
    env: Mapping[str, str] | None = None,
    redact: Callable[[str], str] | None = None,
    approvals: Callable[[], int] | None = None,
) -> bool:
    """Wire the proactive features into Hermes (SPEC 5.2); True when every hook was set.

    Installs the profile people of ``meeting_prep`` (the same source as the watcher's), then
    registers the proactive ``pre_llm_call`` hook and the five activity hooks of
    ``ActivityRecorder.callbacks()`` (``on_session_end`` included), each through
    ``ctx.register_hook`` and only when the context has it. The plugin entry point calls
    this after the guard hooks. ``redact`` is the guard's redaction; ``approvals`` counts
    the pending send approvals for the recap (the entry point passes the read-only
    ``send_tools.pending_count``; this module never imports the send module).
    """
    settings: Mapping[str, str] = os.environ if env is None else env
    people = ProfilePeople(settings)
    calendar_intel.configure_profile_people(people)
    register = getattr(ctx, "register_hook", None)
    if not callable(register):
        return False
    hook = make_pre_llm_call_hook(
        ctx,
        lambda: live_deps(settings, redact=redact, people=people, approvals=approvals),
    )
    recorder = ActivityRecorder(lambda: Ledger.from_env(settings), env=settings)
    done = True
    for name, callback in (("pre_llm_call", hook), *recorder.callbacks()):
        try:
            register(name, callback)
        except Exception:
            done = False
    return done
