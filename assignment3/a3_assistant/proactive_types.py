"""Shared types of the proactive features: briefing, recap, watcher and their ledgers.

Every module of the proactive features exchanges these values, so the renderers and the
watcher stay pure functions of their inputs and a fixed clock (T-PRO-01 to T-PRO-03,
T-PRO-11). Text that came from mail, the calendar or a search result is already cleaned by
the tool parsers when it reaches these types; it is still untrusted data and is shown as
quoted data, never followed. Standard library only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

from .calendar_tools import Event

# The three job names are fixed by ADR 0050 point 14; registration matches jobs by name.
BRIEFING_JOB = "a3-briefing"
RECAP_JOB = "a3-recap"
WATCHER_JOB = "a3-watcher"
PROACTIVE_JOBS: tuple[str, ...] = (BRIEFING_JOB, RECAP_JOB, WATCHER_JOB)

# A proactive run is started by its schedule or by the operator run-now path (T-PRO-06).
TRIGGER_SCHEDULE = "schedule"
TRIGGER_RUN_NOW = "run_now"
TRIGGERS: tuple[str, ...] = (TRIGGER_SCHEDULE, TRIGGER_RUN_NOW)

# Hermes suppresses delivery of a successful cron reply that starts with "[SILENT]"
# (gateway/response_filters.py in Hermes v0.22.7). The reply is a whole sentence so that
# the turn finalizer never treats it as a cut-off fragment and appends an explanation.
SILENT_PREFIX = "[SILENT]"
SILENT_REPLY = "[SILENT] Nothing new to report since the last check."

# Telegram is the delivery channel of every proactive job (ADR 0009, ADR 0046 point 6).
DELIVERY_CHANNEL = "telegram"

# Length limits of delivered text.
BRIEFING_MAX_CHARS = 1500  # T-PRO-01
RECAP_MAX_CHARS = 1500
ALERT_MAX_CHARS = 1500


@dataclass(frozen=True)
class SourceFailure:
    """An upstream that could not be read. ``part`` names it in the delivered text
    (for example "calendar", "mail", "weather", "deadlines", "news")."""

    part: str
    reason: str


@dataclass(frozen=True)
class MailItem:
    """Metadata of one message, cleaned by the email tool parsers."""

    message_id: str
    sender: str
    subject: str
    snippet: str
    received: datetime | None
    unread: bool = True
    flagged: bool = False
    urgent: bool = False
    suspicious: bool = False
    signals: tuple[str, ...] = ()


@dataclass(frozen=True)
class DayForecast:
    day: date
    high: float | None
    low: float | None
    rain_chance_percent: float | None
    condition: str
    wind_max_kmh: float | None = None


@dataclass(frozen=True)
class Forecast:
    place: str
    current_temperature: float | None
    days: tuple[DayForecast, ...]
    unit: str = "C"


@dataclass(frozen=True)
class DeadlineItem:
    """One open item of the deadline-radar skill (the custom skill, T-SKILL-04)."""

    deadline_id: str
    title: str
    due: datetime
    urgency: str
    course: str = ""


@dataclass(frozen=True)
class NewsItem:
    title: str
    source: str
    url: str = ""


class ProactiveSources(Protocol):
    """What the proactive jobs read. The live implementation goes through the plugin's
    Google client (the broker), the weather and search transports and the deadline-radar
    module; tests pass fakes. Each method raises ``SourceError`` when its upstream fails."""

    def events(self, start: datetime, end: datetime) -> list[Event]: ...

    def mail(self, query: str, limit: int) -> list[MailItem]: ...

    def forecast(self, location: str, days: int) -> Forecast: ...

    def deadlines(self, now: datetime, days: int) -> list[DeadlineItem]: ...

    def news(self, query: str, limit: int) -> list[NewsItem]: ...

    def pending_approvals(self) -> int: ...


class SourceError(Exception):
    """An upstream read failed. The message is short and holds no secret."""

    def __init__(self, part: str, reason: str) -> None:
        super().__init__(f"{part}: {reason}")
        self.part = part
        self.reason = reason

    def failure(self) -> SourceFailure:
        return SourceFailure(self.part, self.reason)


@dataclass(frozen=True)
class JobOutcome:
    """What one proactive run produced. ``text`` is the reply handed to Hermes delivery
    (``SILENT_REPLY`` when there is nothing to deliver)."""

    job: str
    trigger: str
    text: str
    delivered_text: bool
    records: tuple[dict[str, object], ...] = field(default_factory=tuple)
    marker_decision: str = ""
    error: str = ""
