"""Morning briefing: the text that the a3-briefing job hands to Hermes for delivery.

The text is computed here, not by a model: the plugin hook returns it as the reply of the
cron run (ADR 0060 draft, SPEC section 1). ``render_briefing`` is a pure function of its
inputs, the clock value ``now`` and a ``BriefingConfig``. It reads no file, no clock and
no environment; only ``BriefingConfig.from_env`` reads the environment. The offline tests
therefore check exactly the delivered text (T-PRO-01, T-PRO-11; PRO-10 to PRO-15).

Layout. A header names the local weekday and date, then at most five top-level bullets
(profile rule: short bullet lists, at most five bullets, conclusion first): Calendar with
its free time, Mail, Deadlines (only when enabled), Weather, News (only when enabled).
Each bullet opens with its conclusion (a count, "none" or "not available"); the detail
lines under it are indented and are not bullets.

Rules that the tests hold:

- Every date and time is computed from ``now`` in the configured zone. Relative phrases
  ("today", "in 2 days", "overdue by 6 days") are computed here; none is copied from data,
  and the urgency stored with a deadline is ignored (T-PRO-11).
- External text (mail, calendar entries, search results, deadline titles) is shown as
  quoted data on one line: invisible characters removed (``untrusted.clean_text``),
  whitespace collapsed so that it cannot start a line of its own, double quotes turned
  into single ones so that it cannot close its quotation, and the link and spoiler markup
  of Telegram broken (Hermes converts every reply to Telegram MarkdownV2, Hermes v0.22.7
  plugins/platforms/telegram/adapter.py ``format_message``). An item whose text reads like
  instructions to an assistant (``untrusted.assess``) ends with ``SUSPICIOUS_TAG``. The
  sender of a message is the one external text shown unquoted (the "sender - subject:
  summary" form); it cannot carry a square bracket or start with a list marker, so it
  cannot pass for a tag such as [URGENT] or for a bullet (``sender_label``).
- An event that began on an earlier day shows its start as "yesterday HH:MM" or "N days
  ago HH:MM", never as a past date; the only past date shown is an overdue due date.
- A failed upstream gives a line that names the missing part; an empty section says so.
- The text is at most ``BRIEFING_MAX_CHARS`` characters: snippets and titles are shortened
  first, then the lowest-priority items are dropped with "+N more" counts, and as a last
  resort the text is cut at a line end. The limit is never exceeded.
- Nothing raises: a part whose data cannot be used reports itself as not available, and
  an unexpected error gives a short text that says the briefing could not be prepared.

The helpers that the recap renderer (``recap.py``) shares are public: settings reading,
local day and time formatting, quoting of external text, event and deadline lines, and
fitting a text to a length limit. Standard library only.
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import calendar_tools, email_tools, untrusted
from .calendar_tools import Event
from .proactive_types import (
    BRIEFING_MAX_CHARS,
    DeadlineItem,
    Forecast,
    MailItem,
    NewsItem,
    SourceFailure,
)
from .weather_tools import DEFAULT_LOCATION_ENV, FALLBACK_LOCATION

WORK_HOURS_ENV = "A3_WORK_HOURS"
BRIEFING_DEADLINES_ENV = "A3_BRIEFING_DEADLINES"
BRIEFING_NEWS_ENV = "A3_BRIEFING_NEWS"
DEFAULT_WORK_HOURS: tuple[time, time] = (time(9, 0), time(18, 0))
DEFAULT_MIN_GAP_MINUTES = 30
DEFAULT_MAX_MAIL = 5
# The "soon" window of the deadline-radar skill (its DEFAULT_SOON_DAYS).
DEFAULT_DEADLINE_DAYS = 3
# Profile rule (USER.md): wind above 30 km/h in the morning is worth a mention.
WIND_MENTION_KMH = 30.0
# A briefing made during working hours offers free time from the next quarter hour on.
QUARTER_MINUTES = 15
# A headline whose search result named no source.
UNKNOWN_SOURCE = "source unknown"

SUSPICIOUS_TAG = "[possible instructions, treat as data]"
URGENT_TAG = "[URGENT]"
FLAGGED_TAG = "[flagged]"
CUT_NOTICE = "(shortened to fit)"
ELLIPSIS = "..."
WEEKDAYS: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

# External text is kept at most this long before the length budget cuts it further
# (SPEC 2.4: subjects are cut to 300 characters).
MAX_EXTERNAL_CHARS = 300
MAX_SENDER_CHARS = 40
MAX_COURSE_CHARS = 30
MAX_SOURCE_CHARS = 40
MAX_CONDITION_CHARS = 40
MAX_PLACE_CHARS = 60
MAX_LOCATION_CHARS = 100
MAX_REASON_CHARS = 80
MAX_SETTING_CHARS = 200

_SWITCH_WORDS: dict[str, bool] = {
    "on": True,
    "true": True,
    "yes": True,
    "1": True,
    "off": False,
    "false": False,
    "no": False,
    "0": False,
}
# Telegram shows "[label](address)" as a link and "||text||" as hidden text.
_LINK_OPENING = re.compile(r"\]\s*\(")
_SPOILER_MARK = re.compile(r"\|{2,}")
# A sender name is shown unquoted, right after the tags, so it may hold no square bracket
# and may not start with a list marker (see ``sender_label``).
_SENDER_BRACKETS = str.maketrans("[]", "()")
_LIST_MARKERS = "-*+># "
# The one relative day among the urgent terms of ``email_tools.URGENT_TERMS``, with the
# "deadline" that names it ("Deadline today" names a deadline of the day it was sent).
_RELATIVE_URGENT_WORD = re.compile(r"\b(?:deadline[\s:-]+)?today\b", re.IGNORECASE)


# --- Settings -------------------------------------------------------------------------


def load_zone(name: str) -> ZoneInfo | None:
    """The time zone called ``name``, or None when there is no zone of that name."""
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        return None


def parse_hours(text: str) -> tuple[time, time] | None:
    """A range written as HH:MM-HH:MM with the start before the end, else None."""
    first, dash, last = text.partition("-")
    if not dash:
        return None
    start = calendar_tools.parse_clock(first.strip())
    end = calendar_tools.parse_clock(last.strip())
    if start is None or end is None or end <= start:
        return None
    return start, end


def hours_text(hours: tuple[time, time]) -> str:
    """The range written back as HH:MM-HH:MM."""
    return f"{hours[0]:%H:%M}-{hours[1]:%H:%M}"


class SettingsReader:
    """Reads proactive settings from an environment mapping when they are needed.

    A value that cannot be used is replaced by its default and noted in ``problems``. A
    note names the variable and the default, never the value, because a variable may hold
    anything. The caller writes the notes to its log once (SPEC section 3: a bad value
    never fails a run).
    """

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self._env: Mapping[str, str] = os.environ if env is None else env
        self._problems: list[str] = []

    @property
    def problems(self) -> tuple[str, ...]:
        return tuple(self._problems)

    def text(self, name: str, limit: int = MAX_SETTING_CHARS) -> str:
        """The value with its whitespace collapsed and cut to ``limit``; "" when unset."""
        value = self._env.get(name, "")
        return " ".join(value.split())[:limit] if isinstance(value, str) else ""

    def zone(self) -> ZoneInfo:
        """The zone of A3_TIMEZONE, else the default zone, else UTC (calendar_tools rule).

        ``ZoneInfo`` itself raises only on a platform without any time zone database,
        which ``calendar_tools.configured_timezone`` needs as well.
        """
        name = self.text(calendar_tools.TIMEZONE_ENV)
        if name:
            configured = load_zone(name)
            if configured is not None:
                return configured
            self._note(calendar_tools.TIMEZONE_ENV, "time zone", calendar_tools.DEFAULT_TIMEZONE)
        default = load_zone(calendar_tools.DEFAULT_TIMEZONE)
        return default if default is not None else ZoneInfo("UTC")

    def clock(self, name: str, default: time) -> time:
        """A time of day written as HH:MM."""
        raw = self.text(name)
        if not raw:
            return default
        parsed = calendar_tools.parse_clock(raw)
        if parsed is None:
            self._note(name, "time written as HH:MM", f"{default:%H:%M}")
            return default
        return parsed

    def switch(self, name: str, default: bool) -> bool:
        """on/off (also true/false, yes/no, 1/0), in any case."""
        raw = self.text(name).lower()
        if not raw:
            return default
        if raw in _SWITCH_WORDS:
            return _SWITCH_WORDS[raw]
        self._note(name, "switch (on or off)", "on" if default else "off")
        return default

    def hours(self, name: str, default: tuple[time, time]) -> tuple[time, time]:
        """A range of the day written as HH:MM-HH:MM."""
        raw = self.text(name)
        if not raw:
            return default
        parsed = parse_hours(raw)
        if parsed is None:
            self._note(name, "range written as HH:MM-HH:MM", hours_text(default))
            return default
        return parsed

    def _note(self, name: str, kind: str, default: str) -> None:
        self._problems.append(f"{name} is not a valid {kind}; using the default {default}")


@dataclass(frozen=True)
class BriefingConfig:
    """Settings of the briefing (SPEC section 3); the defaults are the profile's.

    ``deadline_days`` is how far ahead a deadline counts as due soon (the deadline-radar
    default); ``problems`` lists the settings that were replaced by their defaults.
    """

    tz: ZoneInfo
    location: str = FALLBACK_LOCATION
    work_start: time = DEFAULT_WORK_HOURS[0]
    work_end: time = DEFAULT_WORK_HOURS[1]
    min_gap_minutes: int = DEFAULT_MIN_GAP_MINUTES
    deadlines_enabled: bool = True
    news_enabled: bool = False
    max_mail: int = DEFAULT_MAX_MAIL
    deadline_days: int = DEFAULT_DEADLINE_DAYS
    problems: tuple[str, ...] = ()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> BriefingConfig:
        """Read A3_TIMEZONE, A3_DEFAULT_LOCATION, A3_WORK_HOURS, A3_BRIEFING_DEADLINES and
        A3_BRIEFING_NEWS from ``env`` (the process environment when None)."""
        settings = SettingsReader(env)
        tz = settings.zone()
        work_start, work_end = settings.hours(WORK_HOURS_ENV, DEFAULT_WORK_HOURS)
        location = settings.text(DEFAULT_LOCATION_ENV, MAX_LOCATION_CHARS) or FALLBACK_LOCATION
        deadlines_enabled = settings.switch(BRIEFING_DEADLINES_ENV, True)
        news_enabled = settings.switch(BRIEFING_NEWS_ENV, False)
        return cls(
            tz=tz,
            location=location,
            work_start=work_start,
            work_end=work_end,
            deadlines_enabled=deadlines_enabled,
            news_enabled=news_enabled,
            problems=settings.problems,
        )


@dataclass(frozen=True)
class BriefingInputs:
    """What the briefing job read. A part that could not be read is a ``SourceFailure``;
    ``deadlines`` and ``news`` are None when their section is disabled."""

    events: Sequence[Event] | SourceFailure
    mail: Sequence[MailItem] | SourceFailure
    forecast: Forecast | SourceFailure
    deadlines: Sequence[DeadlineItem] | SourceFailure | None = None
    news: Sequence[NewsItem] | SourceFailure | None = None


# --- Shared helpers (the recap uses them too) -----------------------------------------


@dataclass(frozen=True)
class LocalDay:
    """The fixed clock of one rendering: the instant, the zone and the local date."""

    now: datetime
    tz: ZoneInfo
    day: date

    @classmethod
    def of(cls, now: datetime, tz: ZoneInfo) -> LocalDay:
        """A naive ``now`` is read as UTC, so the result never depends on the host's zone."""
        instant = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
        return cls(instant, tz, instant.astimezone(tz).date())

    def midnight(self, offset_days: int = 0) -> datetime:
        """The local midnight that starts the day ``offset_days`` after this one."""
        return calendar_tools.day_start(self.day + timedelta(days=offset_days), self.tz)

    def instant(self, clock: time, offset_days: int = 0) -> datetime:
        """A local time of day on this day (or ``offset_days`` later), as an instant."""
        return calendar_tools.local_instant(self.day + timedelta(days=offset_days), clock, self.tz)

    def clock(self, moment: datetime) -> str:
        """HH:MM in the local zone."""
        return moment.astimezone(self.tz).strftime("%H:%M")

    def date_of(self, moment: datetime) -> date:
        """The local date an instant falls on."""
        return moment.astimezone(self.tz).date()


class UnusableData(SourceFailure):
    """A part whose data arrived but could not be prepared for the text (``reason`` names
    the error type). It is reported in that part's own line, as a failed upstream is, so
    one bad item never takes the whole text down (SPEC 2.12)."""


def guarded[T, R](
    part: str, value: T | SourceFailure, prepare: Callable[[T], R]
) -> R | SourceFailure:
    """``prepare(value)``; the failure as given when the part failed upstream, and
    ``UnusableData`` when preparing it raised."""
    if isinstance(value, SourceFailure):
        return value
    try:
        return prepare(value)
    except Exception as exc:
        return UnusableData(part, type(exc).__name__)


def long_date(day: date) -> str:
    """'Thursday 2026-01-15' (weekday names are fixed English, never the host locale)."""
    return f"{WEEKDAYS[day.weekday()]} {day.isoformat()}"


def plural(count: int, word: str) -> str:
    """'1 event', '2 events': a count with its noun."""
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def shorten(text: str, limit: int) -> str:
    """``text`` cut to at most ``limit`` characters, at a word boundary when one is near."""
    if len(text) <= limit:
        return text
    if limit <= len(ELLIPSIS):
        return text[: max(limit, 0)]
    cut = text[: limit - len(ELLIPSIS)]
    space = cut.rfind(" ")
    if space >= len(cut) // 2:
        cut = cut[:space]
    return cut.rstrip() + ELLIPSIS


def one_line(text: str, limit: int) -> str:
    """External text made safe to show inside one line of our own text.

    Invisible characters are removed (``untrusted.clean_text``), whitespace runs become one
    space so that the text cannot start a line (or a bullet) of its own, double quotes
    become single quotes so that it cannot end the quotation it is shown in, the link and
    spoiler markup of Telegram is broken, and the result is cut to ``limit``.
    """
    cleaned = untrusted.clean_text(text)[0] if isinstance(text, str) else ""
    flat = " ".join(cleaned.split()).replace('"', "'")
    flat = _SPOILER_MARK.sub("|", _LINK_OPENING.sub("] (", flat))
    return shorten(flat, limit)


def is_suspicious(*texts: str) -> bool:
    """True when the texts read like instructions to an assistant (``untrusted.assess``)."""
    return untrusted.assess(*texts).suspicious


def tagged(text: str, suspicious: bool) -> str:
    """The line with SUSPICIOUS_TAG at its end when its external text is suspicious."""
    return f"{text} {SUSPICIOUS_TAG}" if suspicious else text


@dataclass(frozen=True)
class QuotedRow:
    """A detail line: text of our own around one piece of external text.

    ``quoted`` was cleaned by ``one_line``; ``render`` cuts it to the width that the length
    budget allows, shows it in double quotes, and adds ``SUSPICIOUS_TAG`` when the item
    reads like instructions (T-PRO-01: injection text is shown as quoted data).
    """

    before: str
    quoted: str
    after: str = ""
    suspicious: bool = False

    def render(self, width: int) -> str:
        return tagged(f'{self.before}"{shorten(self.quoted, width)}"{self.after}', self.suspicious)


def more_line(total: int, shown: int, what: str) -> list[str]:
    """['+N more <what>s'] for the items that were left out, or [] when none was."""
    hidden = total - shown
    return [f"+{plural(hidden, 'more ' + what)}"] if hidden > 0 else []


def failure_text(failure: SourceFailure, service: str, problem: str = "did not answer") -> str:
    """'not available - <service> did not answer (<reason>)': names what is missing.

    ``problem`` says what went wrong when "did not answer" does not fit the source (a
    ledger file "could not be read").
    """
    reason = one_line(failure.reason, MAX_REASON_CHARS)
    if isinstance(failure, UnusableData):
        return f"not available - the data from {service} could not be used ({reason})"
    detail = f" ({reason})" if reason else ""
    return f"not available - {service} {problem}{detail}"


def days_before(count: int) -> str:
    """'yesterday' or 'N days ago': how far an earlier day lies before the day shown."""
    return "yesterday" if count == 1 else f"{plural(count, 'day')} ago"


def earlier_point(moment: datetime, day: date) -> str:
    """A local moment before ``day`` as 'yesterday HH:MM' or 'N days ago HH:MM'.

    The phrase is computed from ``day`` (the clock's local date), so no past date is shown
    as if it were current (T-PRO-11: every date shown is the clock's local date or a
    computed future date; only an overdue deadline shows its real past due date).
    """
    return f"{days_before((day - moment.date()).days)} {moment:%H:%M}"


def _time_point(moment: datetime, day: date, closing: bool) -> str:
    """HH:MM on ``day``; 24:00 for an end at the next midnight; a later point with its
    date; an earlier point as a phrase computed from ``day`` (``earlier_point``)."""
    if moment.date() == day:
        return moment.strftime("%H:%M")
    if closing and moment.date() == day + timedelta(days=1) and moment.time() == time(0, 0):
        return "24:00"
    if moment.date() < day:
        return earlier_point(moment, day)
    return moment.strftime("%Y-%m-%d %H:%M")


def event_span(event: Event, day: date, tz: ZoneInfo) -> str:
    """'HH:MM-HH:MM' in local time, as seen from ``day`` (the clock's local date when the
    event may have started earlier); 'A to B' when a point lies on another day: a later
    point carries its date, an earlier one reads 'yesterday HH:MM' or 'N days ago HH:MM'."""
    start = _time_point(event.start.astimezone(tz), day, closing=False)
    end = _time_point(event.end.astimezone(tz), day, closing=True)
    joint = "-" if len(start) == len(end) == len("HH:MM") else " to "
    return f"{start}{joint}{end}"


def _through(event: Event, day: date, tz: ZoneInfo) -> str:
    """' (through YYYY-MM-DD)' for an all-day event that goes on after ``day``."""
    last = event.end.astimezone(tz).date() - timedelta(days=1)
    return f" (through {last.isoformat()})" if last > day else ""


def event_row(event: Event, day: date, tz: ZoneInfo, note: str = "") -> QuotedRow:
    """An event as data: 'HH:MM-HH:MM "title"' in local time, or 'All day: "title"'.

    An all-day event blocks no time and an event shown as free does not either
    (calendar_tools rules); the second is marked so that a free block next to it reads
    right. The title, location and description are scanned for instructions.
    """
    title = one_line(event.title, MAX_EXTERNAL_CHARS) or "(no title)"
    suspicious = calendar_tools.event_assessment(event).suspicious
    if event.all_day:
        return QuotedRow("All day: ", title, _through(event, day, tz) + note, suspicious)
    free = "" if event.busy else " (shown as free)"
    return QuotedRow(f"{event_span(event, day, tz)} ", title, free + note, suspicious)


def relative_due(due: datetime, local: LocalDay) -> str:
    """How far a due instant is from the clock, computed here and never taken from data
    (T-PRO-11: a stored "tomorrow" from a week ago becomes "overdue by 6 days")."""
    days = (local.date_of(due) - local.day).days
    if due < local.now:
        return (
            f"overdue since {local.clock(due)}"
            if days == 0
            else f"overdue by {plural(-days, 'day')}"
        )
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    return f"in {days} days"


@dataclass(frozen=True)
class DueItem:
    """A deadline that is overdue or due soon, with its line computed from the clock."""

    due: datetime
    overdue: bool
    due_today: bool
    row: QuotedRow


def deadline_row(item: DeadlineItem, due: datetime, local: LocalDay) -> QuotedRow:
    """'"title" (course) - due YYYY-MM-DD HH:MM (relative phrase)'."""
    course = one_line(item.course, MAX_COURSE_CHARS)
    when = due.astimezone(local.tz).strftime("%Y-%m-%d %H:%M")
    after = (f" ({course})" if course else "") + f" - due {when} ({relative_due(due, local)})"
    title = one_line(item.title, MAX_EXTERNAL_CHARS) or "(no title)"
    return QuotedRow("", title, after, is_suspicious(item.title, item.course))


def due_items(items: Sequence[DeadlineItem], local: LocalDay, days: int) -> tuple[DueItem, ...]:
    """Deadlines that are overdue or due within ``days`` local days, soonest first.

    A due time without a zone is local time (the deadline-radar store keeps local times).
    The urgency stored with an item is not read: it was computed on another day.
    """
    chosen: list[tuple[datetime, DeadlineItem]] = []
    for item in items:
        due = item.due if item.due.tzinfo is not None else item.due.replace(tzinfo=local.tz)
        if due < local.now or (local.date_of(due) - local.day).days <= days:
            chosen.append((due, item))
    chosen.sort(key=lambda pair: (pair[0], pair[1].title, pair[1].deadline_id))
    return tuple(
        DueItem(
            due=due,
            overdue=due < local.now,
            due_today=due >= local.now and local.date_of(due) == local.day,
            row=deadline_row(item, due, local),
        )
        for due, item in chosen
    )


def assemble(header: str, sections: Iterable[Sequence[str]]) -> str:
    """The header line, then one top-level bullet per section ("- " and its first line)
    with the rest of the section indented under it. Detail lines are never bullets, so
    the text has exactly as many bullets as sections (profile rule: at most five)."""
    lines = [header]
    for first, *details in sections:
        lines.append(f"- {first}")
        lines.extend(f"  {detail}" for detail in details)
    return "\n".join(lines)


def budgets[B](first: B, steps: Sequence[Callable[[B], B | None]]) -> Iterator[B]:
    """``first``, then ever smaller budgets: each step is applied until it gives None."""
    budget = first
    yield budget
    for step in steps:
        while (smaller := step(budget)) is not None:
            budget = smaller
            yield budget


def cut_to(text: str, limit: int) -> str:
    """``text`` cut at a line end so that it and ``CUT_NOTICE`` fit in ``limit``."""
    if len(text) <= limit:
        return text
    notice = "\n" + CUT_NOTICE
    if limit <= len(notice):
        return text[: max(limit, 0)]
    kept = text[: limit - len(notice)]
    line_end = kept.rfind("\n")
    return (kept[:line_end] if line_end > 0 else kept) + notice


def fit_text(texts: Iterable[str], limit: int) -> str:
    """The first text of at most ``limit`` characters; when none fits, the last (most
    compact) one cut to the limit, so the limit is never exceeded (SPEC 4.2)."""
    last = ""
    for text in texts:
        if len(text) <= limit:
            return text
        last = text
    return cut_to(last, limit)


def unavailable_text(name: str, exc: Exception) -> str:
    """The whole reply when rendering failed unexpectedly (SPEC 2.12: degrade and report)."""
    return f"{name} could not be prepared this time (internal error: {type(exc).__name__})."


# --- Briefing sections ----------------------------------------------------------------


@dataclass(frozen=True)
class _Budget:
    """How much of each section the text holds: widths of external text, then counts."""

    snippet: int
    subject: int
    title: int
    events: int
    free: int
    mail: int
    deadlines: int
    news: int


# Shorter snippets first, then shorter subjects and titles, then fewer items, the lowest
# priority first (profile order: Calendar, Mail, Deadlines, Weather, News).
_STEPS: tuple[Callable[[_Budget], _Budget | None], ...] = (
    lambda b: replace(b, snippet=60) if b.snippet > 60 else None,
    lambda b: replace(b, snippet=40, subject=50, title=40) if b.snippet > 40 else None,
    lambda b: replace(b, snippet=25, subject=35, title=30) if b.snippet > 25 else None,
    lambda b: replace(b, news=b.news - 1) if b.news > 0 else None,
    lambda b: replace(b, deadlines=b.deadlines - 1) if b.deadlines > 1 else None,
    lambda b: replace(b, mail=b.mail - 1) if b.mail > 1 else None,
    lambda b: replace(b, events=b.events - 1) if b.events > 1 else None,
    lambda b: replace(b, free=b.free - 1) if b.free > 1 else None,
)


def _first_budget(config: BriefingConfig) -> _Budget:
    """The most generous budget: up to ``max_mail`` messages (T-PRO-01: up to five)."""
    return _Budget(
        snippet=90,
        subject=70,
        title=50,
        events=10,
        free=6,
        mail=max(config.max_mail, 0),
        deadlines=5,
        news=3,
    )


@dataclass(frozen=True)
class _Calendar:
    """Today's events (all-day first, then by start), the first start, the next start
    still to come, and the free blocks of what is left of the working day: from
    ``window_start`` (the start of working hours, or a later clock) to the end of working
    hours; ``window_start`` is None once working hours are over."""

    rows: tuple[QuotedRow, ...]
    first_start: datetime | None
    free: tuple[tuple[datetime, datetime], ...]
    next_start: datetime | None = None
    window_start: datetime | None = None
    later: bool = False


def _event_order(event: Event) -> tuple[bool, datetime, datetime, str, str]:
    """All-day events first, then by start; ties broken so the order never depends on input."""
    return (not event.all_day, event.start, event.end, event.title, event.event_id)


def free_window_start(local: LocalDay, config: BriefingConfig) -> datetime | None:
    """Where the free time of the day starts: the start of working hours, or, for a
    briefing made later in the day (a run-now), the clock rounded up to the next quarter
    hour, so that no block that has already passed is offered as free time (T-PRO-01,
    T-PRO-11). None once working hours are over."""
    day_start = local.instant(config.work_start)
    day_end = local.instant(config.work_end)
    start = day_start
    if local.now > day_start:
        # Rounded on the local clock (a zone may be 30 or 45 minutes off UTC).
        clock = local.now.astimezone(local.tz)
        spare = timedelta(
            minutes=clock.minute % QUARTER_MINUTES,
            seconds=clock.second,
            microseconds=clock.microsecond,
        )
        rounded = clock - spare
        start = rounded if rounded == clock else rounded + timedelta(minutes=QUARTER_MINUTES)
    return start if start < day_end else None


def _prepare_calendar(
    events: Sequence[Event], local: LocalDay, config: BriefingConfig
) -> _Calendar:
    """Events that share time with today, and the gaps of at least ``min_gap_minutes``
    between busy events in what is left of working hours (``free_window_start``,
    ``calendar_tools.find_free_slots``)."""
    start, end = local.midnight(), local.midnight(1)
    todays = sorted((e for e in events if e.start < end and start < e.end), key=_event_order)
    starts = [e.start for e in todays if not e.all_day and e.start >= start]
    window = free_window_start(local, config)
    free: list[tuple[datetime, datetime]] = []
    if window is not None:
        free = calendar_tools.find_free_slots(
            list(events),
            window,
            local.instant(config.work_end),
            timedelta(minutes=config.min_gap_minutes),
        )
    return _Calendar(
        rows=tuple(event_row(event, local.day, local.tz) for event in todays),
        first_start=min(starts, default=None),
        free=tuple(free),
        next_start=min((moment for moment in starts if moment >= local.now), default=None),
        window_start=window,
        later=window != local.instant(config.work_start),
    )


def _free_line(data: _Calendar, local: LocalDay, config: BriefingConfig, shown: int) -> str:
    """The free blocks, or the explicit statement that there is none (T-PRO-01). Later in
    the day only what is left of working hours counts."""
    hours = f"{config.work_start:%H:%M}-{config.work_end:%H:%M}"
    if data.window_start is None:
        return (
            f"No free block of {config.min_gap_minutes} minutes or more left today "
            f"(working hours {hours} are over)"
        )
    if not data.free:
        what = "left today " if data.later else ""
        return (
            f"No free block of {config.min_gap_minutes} minutes or more {what}between "
            f"{local.clock(data.window_start)} and {config.work_end:%H:%M}"
        )
    spans = [f"{local.clock(start)}-{local.clock(end)}" for start, end in data.free[:shown]]
    hidden = len(data.free) - len(spans)
    more = f", +{hidden} more" if hidden else ""
    rest = " for the rest of the day" if data.later else ""
    return f"Free{rest} ({config.min_gap_minutes} min or more): {', '.join(spans)}{more}"


def _calendar_lines(
    data: _Calendar | SourceFailure, local: LocalDay, config: BriefingConfig, budget: _Budget
) -> list[str]:
    """Today's events in local time, all-day events named as such, and the free blocks;
    "no events today" when empty (T-PRO-01, PRO-10)."""
    if isinstance(data, SourceFailure):
        return [f"Calendar: {failure_text(data, 'the calendar service')}; free time is unknown"]
    if data.rows:
        first = f", first at {local.clock(data.first_start)}" if data.first_start else ""
        if data.first_start is not None and data.first_start < local.now:
            # A briefing made later in the day (a run-now) also says what is still to come.
            upcoming = data.next_start
            first += f", next at {local.clock(upcoming)}" if upcoming else ", none still to come"
        head = f"Calendar: {plural(len(data.rows), 'event')} today{first}"
    else:
        head = "Calendar: no events today"
    shown = data.rows[: budget.events]
    return [
        head,
        *(row.render(budget.title) for row in shown),
        *more_line(len(data.rows), len(shown), "event"),
        _free_line(data, local, config, budget.free),
    ]


@dataclass(frozen=True)
class _MailRow:
    """One message as shown: 'sender - "subject": "summary"' (T-PRO-01, PRO-12), with
    ' (received N days ago)' for a message from an earlier day (T-PRO-11)."""

    tags: str
    sender: str
    subject: str
    snippet: str
    urgent: bool
    suspicious: bool
    age: str = ""

    def render(self, budget: _Budget) -> str:
        subject = shorten(self.subject, budget.subject)
        summary = shorten(self.snippet, budget.snippet)
        received = f" (received {self.age})" if self.age else ""
        line = f'{self.tags}{self.sender} - "{subject}": "{summary}"{received}'
        return tagged(line, self.suspicious)


def sender_name(sender: str) -> str:
    """The display name of a From header ('Name <address>'), else the address."""
    name, bracket, rest = sender.partition("<")
    name = name.strip().strip("'\"").strip()
    if name:
        return name
    return rest.split(">", 1)[0].strip() if bracket else sender.strip()


def sender_label(sender: str) -> str:
    """The sender as shown at the start of a mail line, outside any quotation.

    The display name is chosen by whoever sent the message, so it is flattened to one line
    (``one_line``), its square brackets become parentheses so that it cannot pass for one
    of the tags that precede it ([URGENT], [flagged]), and a leading list marker is
    dropped so that the line does not read as a bullet of its own.
    """
    name = one_line(sender_name(sender), MAX_SENDER_CHARS).translate(_SENDER_BRACKETS)
    return name.lstrip(_LIST_MARKERS) or "(unknown sender)"


def _received(item: MailItem) -> datetime | None:
    received = item.received
    if received is not None and received.tzinfo is None:
        received = received.replace(tzinfo=UTC)
    return received


def _days_old(item: MailItem, local: LocalDay) -> int:
    """How many local days before the briefing's day a message arrived; 0 for today or
    an unknown time."""
    received = _received(item)
    return max(0, (local.day - local.date_of(received)).days) if received else 0


def urgent_today(item: MailItem, local: LocalDay) -> bool:
    """The message's urgent flag as it holds on the briefing's day (T-PRO-11).

    The urgency heuristic (``email_tools.is_urgent``) counts the word "today"; in a message
    from an earlier day that word, and a "deadline today", named the day it was sent, not
    this one. Such a message is not urgent any more when nothing else in it is urgent.
    """
    if not item.urgent or _days_old(item, local) == 0:
        return item.urgent
    text = f"{item.subject}\n{item.snippet}"
    if not email_tools.is_urgent(item.subject, item.snippet):
        return True  # urgent for another reason than its words (the parser's flag)
    return email_tools.is_urgent(_RELATIVE_URGENT_WORD.sub(" ", text), "")


def _mail_rank(item: MailItem, local: LocalDay) -> tuple[bool, bool, float, str]:
    """Urgent first, then flagged, then the newest."""
    received = _received(item)
    newest_first = -received.timestamp() if received is not None else 0.0
    return (not urgent_today(item, local), not item.flagged, newest_first, item.message_id)


def _mail_row(item: MailItem, local: LocalDay) -> _MailRow:
    urgent = urgent_today(item, local)
    tags = "".join(
        f"{tag} " for tag, present in ((URGENT_TAG, urgent), (FLAGGED_TAG, item.flagged)) if present
    )
    suspicious = (
        item.suspicious
        or bool(item.signals)
        or is_suspicious(item.sender, item.subject, item.snippet)
    )
    days = _days_old(item, local)
    return _MailRow(
        tags=tags,
        sender=sender_label(item.sender),
        subject=one_line(item.subject, MAX_EXTERNAL_CHARS) or "(no subject)",
        snippet=one_line(item.snippet, MAX_EXTERNAL_CHARS) or "(no preview)",
        urgent=urgent,
        suspicious=suspicious,
        age=days_before(days) if days else "",
    )


def _mail_rows(mail: Sequence[MailItem], local: LocalDay) -> tuple[_MailRow, ...]:
    """Unread or flagged messages, the most pressing first."""
    wanted = sorted(
        (item for item in mail if item.unread or item.flagged),
        key=lambda item: _mail_rank(item, local),
    )
    return tuple(_mail_row(item, local) for item in wanted)


def _mail_lines(rows: tuple[_MailRow, ...] | SourceFailure, budget: _Budget) -> list[str]:
    """Up to ``budget.mail`` unread or flagged messages, one line each, and a count of the
    rest; "no unread or flagged mail" when empty (T-PRO-01, PRO-12)."""
    if isinstance(rows, SourceFailure):
        return [f"Mail: {failure_text(rows, 'the mail service')}"]
    if not rows:
        return ["Mail: no unread or flagged mail"]
    urgent = sum(1 for row in rows if row.urgent)
    head = f"Mail: {len(rows)} unread or flagged" + (f", {urgent} urgent" if urgent else "")
    shown = rows[: budget.mail]
    return [
        head,
        *(row.render(budget) for row in shown),
        *more_line(len(rows), len(shown), "message"),
    ]


def _deadline_lines(
    items: tuple[DueItem, ...] | SourceFailure, config: BriefingConfig, budget: _Budget
) -> list[str]:
    """Overdue, today's and soon-due items with their absolute due time and a phrase
    computed from the clock (T-PRO-01, T-PRO-11, PRO-14)."""
    if isinstance(items, SourceFailure):
        return [f"Deadlines: {failure_text(items, 'the deadline radar')}"]
    window = f"due in the next {plural(config.deadline_days, 'day')}"
    if not items:
        return [f"Deadlines: none overdue or {window}"]
    overdue = sum(1 for item in items if item.overdue)
    today = sum(1 for item in items if item.due_today)
    counts = ((overdue, "overdue"), (today, "due today"), (len(items) - overdue - today, window))
    head = "Deadlines: " + ", ".join(f"{count} {what}" for count, what in counts if count)
    shown = items[: budget.deadlines]
    return [
        head,
        *(item.row.render(budget.title) for item in shown),
        *more_line(len(items), len(shown), "deadline"),
    ]


def _finite(value: float | None) -> float | None:
    """The number, or None when it is missing or not finite (a NaN cannot be rounded)."""
    return value if value is not None and math.isfinite(value) else None


def celsius(value: float | None, unit: str) -> str:
    """Whole degrees Celsius; a Fahrenheit value is converted (profile: Celsius)."""
    known = _finite(value)
    if known is None:
        return "unknown"
    if unit.strip().upper().endswith("F"):
        known = (known - 32.0) * 5.0 / 9.0
    return f"{round(known)}C"


def _weather_line(forecast: Forecast, local: LocalDay, config: BriefingConfig) -> str:
    """Place, today's high and low, condition, rain chance, and wind above 30 km/h."""
    place = one_line(forecast.place, MAX_PLACE_CHARS) or one_line(config.location, MAX_PLACE_CHARS)
    today = next((entry for entry in forecast.days if entry.day == local.day), None)
    if today is None:
        return f"Weather for {place}: the forecast service sent no forecast for {local.day}"
    parts = [
        f"high {celsius(today.high, forecast.unit)}",
        f"low {celsius(today.low, forecast.unit)}",
        one_line(today.condition, MAX_CONDITION_CHARS) or "conditions unknown",
    ]
    rain = _finite(today.rain_chance_percent)
    if rain is not None:
        parts.append(f"rain chance {round(rain)}%")
    wind = _finite(today.wind_max_kmh)
    if wind is not None and wind > WIND_MENTION_KMH:
        # Rounded up, so a wind above the threshold never reads as the threshold itself.
        parts.append(f"wind up to {math.ceil(wind)} km/h")
    return f"Weather for {place}: {', '.join(parts)}"


def _weather(forecast: Forecast | SourceFailure, local: LocalDay, config: BriefingConfig) -> str:
    """The weather line, or a line that names the missing forecast for the configured
    location (T-PRO-01, PRO-11)."""
    line = guarded("weather", forecast, lambda found: _weather_line(found, local, config))
    if isinstance(line, SourceFailure):
        place = one_line(config.location, MAX_PLACE_CHARS)
        return f"Weather for {place}: {failure_text(line, 'the forecast service')}"
    return line


def _news_rows(news: Sequence[NewsItem]) -> tuple[QuotedRow, ...]:
    """Each headline as quoted data with its source (search results are external text).

    Every row ends with text of its own, " (source unknown)" when the result named none, so
    that no line of the briefing is external text alone: Hermes drops a cron reply whose
    last line reads as a silence marker such as "[SILENT]" (gateway/response_filters.py
    ``is_autonomous_silence_response`` in Hermes v0.22.7).
    """
    rows: list[QuotedRow] = []
    for item in news:
        source = one_line(item.source, MAX_SOURCE_CHARS)
        rows.append(
            QuotedRow(
                "",
                one_line(item.title, MAX_EXTERNAL_CHARS) or "(no title)",
                f" ({source})" if source else f" ({UNKNOWN_SOURCE})",
                is_suspicious(item.title, item.source),
            )
        )
    return tuple(rows)


def _news_lines(rows: tuple[QuotedRow, ...] | SourceFailure, budget: _Budget) -> list[str]:
    """Headlines with their source; the first section to lose items when the text is too
    long, since news has the lowest priority (T-PRO-01, PRO-13)."""
    if isinstance(rows, SourceFailure):
        return [f"News: {failure_text(rows, 'the news search')}"]
    if not rows:
        return ["News: no headlines found"]
    shown = rows[: budget.news]
    return [
        f"News: {plural(len(rows), 'headline')}",
        *(row.render(budget.title) for row in shown),
        *more_line(len(rows), len(shown), "headline"),
    ]


@dataclass(frozen=True)
class _Plan:
    """The briefing's data, prepared once; every budget renders from it."""

    calendar: _Calendar | SourceFailure
    mail: tuple[_MailRow, ...] | SourceFailure
    deadlines: tuple[DueItem, ...] | SourceFailure | None
    weather: str
    news: tuple[QuotedRow, ...] | SourceFailure | None


def _plan(inputs: BriefingInputs, local: LocalDay, config: BriefingConfig) -> _Plan:
    """Prepare each part on its own (a part that fails stays a failure of that part).
    Deadlines and news are prepared only when enabled and given (None = disabled)."""
    deadlines: tuple[DueItem, ...] | SourceFailure | None = None
    if config.deadlines_enabled and inputs.deadlines is not None:
        deadlines = guarded(
            "deadlines",
            inputs.deadlines,
            lambda items: due_items(items, local, config.deadline_days),
        )
    news: tuple[QuotedRow, ...] | SourceFailure | None = None
    if config.news_enabled and inputs.news is not None:
        news = guarded("news", inputs.news, _news_rows)
    return _Plan(
        calendar=guarded(
            "calendar", inputs.events, lambda events: _prepare_calendar(events, local, config)
        ),
        mail=guarded("mail", inputs.mail, lambda mail: _mail_rows(mail, local)),
        deadlines=deadlines,
        weather=_weather(inputs.forecast, local, config),
        news=news,
    )


def _sections(
    plan: _Plan, local: LocalDay, config: BriefingConfig, budget: _Budget
) -> list[list[str]]:
    """The sections in the profile's order; at most five, so at most five bullets."""
    sections = [
        _calendar_lines(plan.calendar, local, config, budget),
        _mail_lines(plan.mail, budget),
    ]
    if plan.deadlines is not None:
        sections.append(_deadline_lines(plan.deadlines, config, budget))
    sections.append([plan.weather])
    if plan.news is not None:
        sections.append(_news_lines(plan.news, budget))
    return sections


def text_limit(limit: int, maximum: int) -> int:
    """The length bound of one rendering: ``limit``, never above ``maximum``, never below 0;
    ``maximum`` when ``limit`` is not a whole number.

    A caller that puts a prefix in front of the text (the "(Catch-up) " of a redelivery,
    SPEC 5.1) passes the maximum minus the prefix, so the delivered text stays within the
    maximum as well (T-PRO-01: at most 1,500 characters).
    """
    if isinstance(limit, bool) or not isinstance(limit, int):
        return maximum
    return max(min(limit, maximum), 0)


def render_briefing(
    inputs: BriefingInputs,
    now: datetime,
    config: BriefingConfig,
    *,
    limit: int = BRIEFING_MAX_CHARS,
) -> str:
    """The briefing text for the local day of ``now`` (T-PRO-01, T-PRO-11).

    At most ``limit`` characters (``BRIEFING_MAX_CHARS`` unless a caller asks for less,
    see ``text_limit``) and at most five top-level bullets. Never raises: an unexpected
    error gives a short text that names the failure.
    """
    try:
        bound = text_limit(limit, BRIEFING_MAX_CHARS)
        local = LocalDay.of(now, config.tz)
        plan = _plan(inputs, local, config)
        header = f"Briefing for {long_date(local.day)} ({config.tz.key})"
        texts = (
            assemble(header, _sections(plan, local, config, budget))
            for budget in budgets(_first_budget(config), _STEPS)
        )
        return fit_text(texts, bound)
    except Exception as exc:
        return unavailable_text("The briefing", exc)
