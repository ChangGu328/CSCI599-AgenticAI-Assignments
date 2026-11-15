"""End-of-day recap: the text that the a3-recap job hands to Hermes for delivery.

Computed here, not by a model (ADR 0060 draft, SPEC section 1), from today's records of
the activity and deliveries ledgers plus tomorrow's calendar, the deadline radar, the
drafts folder and the broker's pending send approvals. ``render_recap`` is a pure function
of its inputs, the clock value ``now`` and a ``RecapConfig`` (T-PRO-02, T-PRO-11;
requirements PRO-16 to PRO-18, PRO-36).

Layout: a header with the local weekday and date, then at most five top-level bullets:
Handled today, Proactive, Awaiting you, Tomorrow, and "Since the last recap at HH:MM" only
when an earlier recap was delivered today. Each bullet opens with its counts.

Rules that the tests hold:

- User requests are the ``turn`` records of the activity ledger on a user channel,
  counted by channel. A cron run is never a request: watcher polls appear only in the
  line "background checks: N watcher polls (not requests from you)", and job runs, seeds
  and deliveries never add to a request count (T-PRO-02, T-PRO-11).
- Only records whose time stamp falls on the local date of ``now`` count. A record with
  no readable time stamp is skipped, and a field of the wrong type reads as absent.
- A ledger that could not be read is given as a ``SourceFailure`` and named in the text
  ("not available - the activity ledger could not be read"); it is never reported as a
  day without requests, briefings or polls.
- Every date and time is computed from ``now`` in the configured zone; deadline phrases
  come from the shared helpers of ``briefing.py`` and ignore the stored urgency. A new
  event that began on an earlier day shows "started yesterday HH:MM", never a past date.
- External text (alert and event titles, draft subjects) is quoted data, tagged when it
  reads like instructions. An empty part says "none"; a failed upstream is named.
- At most ``RECAP_MAX_CHARS`` characters, shortened like the briefing. Never raises.

Ledger fields read (SPEC 4.1): every record has ``kind`` and ``ts``. Activity: ``turn``
(``channel``, ``label``, ``tools``, ``route``, ``outcome``), ``job_run`` (``job``,
``trigger``, ``execution_id``, ``outcome``), ``draft_created``, ``approval_requested``.
Deliveries: ``briefing`` (``id``, ``trigger``, ``execution_id``, ``catch_up``), ``alert``
(``id``, ``alert_kind``, ``title``), ``new_event`` (``title``, ``when``), and ``delivery``
(``refs``, ``outcome``, ``delivery_time``), which gives the outcome of the records it names.

Standard library only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .briefing import (
    MAX_EXTERNAL_CHARS,
    DueItem,
    LocalDay,
    QuotedRow,
    SettingsReader,
    assemble,
    budgets,
    due_items,
    earlier_point,
    event_row,
    failure_text,
    fit_text,
    guarded,
    is_suspicious,
    long_date,
    more_line,
    one_line,
    plural,
    text_limit,
    unavailable_text,
)
from .calendar_tools import Event
from .proactive_types import (
    BRIEFING_JOB,
    RECAP_MAX_CHARS,
    TRIGGER_RUN_NOW,
    TRIGGER_SCHEDULE,
    WATCHER_JOB,
    DeadlineItem,
    MailItem,
    SourceFailure,
)

MEETINGS_NOT_BEFORE_ENV = "A3_MEETINGS_NOT_BEFORE"
DEFAULT_EARLY_CUTOFF = time(10, 0)
DEFAULT_DEADLINE_DAYS = 2
MAX_LABEL_CHARS = 40

# Ledger kinds read here (SPEC 4.1).
TURN = "turn"
JOB_RUN = "job_run"
DRAFT_CREATED = "draft_created"
APPROVAL_REQUESTED = "approval_requested"
BRIEFING = "briefing"
ALERT = "alert"
NEW_EVENT = "new_event"
DELIVERY = "delivery"

# The channels of user turns, in the order shown. A turn on any other channel is no
# request from the user and is not counted (T-PRO-11).
CHANNEL_LABELS: tuple[tuple[str, str], ...] = (
    ("web_ui", "web UI"),
    ("telegram", "Telegram"),
    ("cli", "CLI"),
    ("api", "API"),
    ("unknown", "other"),
)
ROUTE_LABELS: tuple[tuple[str, str], ...] = (
    ("local", "local model"),
    ("cloud", "cloud model"),
    ("unknown", "unknown"),
)
TRIGGER_LABELS: dict[str, str] = {TRIGGER_SCHEDULE: "scheduled", TRIGGER_RUN_NOW: "run now"}
ALERT_KIND_LABELS: dict[str, str] = {
    "meeting": "meeting",
    "catch_up": "meeting, catch-up",
    "urgent_mail": "urgent mail",
    "unanswered_mail": "unanswered mail",
    "deadline": "deadline",
    "watcher_notice": "watcher notice",
    "retry": "retry",
}
# Delivery outcomes as shown; "queued", "unknown" and no outcome yet read as pending.
OUTCOME_LABELS: dict[str, str] = {
    "delivered": "delivered",
    "failed": "failed",
    "suppressed": "suppressed",
    "not_configured": "not configured",
}
PENDING = "pending"
MAX_BRIEFINGS_LISTED = 3
ACTIVITY_LEDGER = "the activity ledger"
DELIVERIES_LEDGER = "the deliveries ledger"
LEDGER_PROBLEM = "could not be read"

Record = Mapping[str, object]


@dataclass(frozen=True)
class RecapConfig:
    """Settings of the recap (SPEC section 3).

    ``early_cutoff`` is read from A3_MEETINGS_NOT_BEFORE: a meeting before the time the
    owner accepts meetings is an early one, worth a warning the evening before (profile:
    no meetings before 10:00). ``deadline_days`` is how far ahead a deadline is shown.
    """

    tz: ZoneInfo
    early_cutoff: time = DEFAULT_EARLY_CUTOFF
    deadline_days: int = DEFAULT_DEADLINE_DAYS
    problems: tuple[str, ...] = ()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> RecapConfig:
        """Read A3_TIMEZONE and A3_MEETINGS_NOT_BEFORE from ``env`` (the process
        environment when None)."""
        settings = SettingsReader(env)
        tz = settings.zone()
        early_cutoff = settings.clock(MEETINGS_NOT_BEFORE_ENV, DEFAULT_EARLY_CUTOFF)
        return cls(tz=tz, early_cutoff=early_cutoff, problems=settings.problems)


@dataclass(frozen=True)
class RecapInputs:
    """What the recap job read. ``activity`` and ``deliveries`` are today's ledger records;
    ``since_last_recap`` is the delivery time of an earlier recap today, if any; a part
    that could not be read is a ``SourceFailure`` (a ledger too: with no data directory,
    say, the recap names the ledger instead of reporting an empty day); ``deadlines`` is
    None when disabled."""

    activity: Sequence[Record] | SourceFailure
    deliveries: Sequence[Record] | SourceFailure
    since_last_recap: datetime | None
    tomorrow_events: Sequence[Event] | SourceFailure
    deadlines: Sequence[DeadlineItem] | SourceFailure | None
    drafts: Sequence[MailItem] | SourceFailure
    pending_approvals: int | SourceFailure


# --- Reading ledger records -----------------------------------------------------------


def _text(record: Record | None, key: str) -> str:
    """A text field; "" when it is missing or not a text (a bad field reads as absent)."""
    value = record.get(key) if record is not None else None
    return value if isinstance(value, str) else ""


def _instant(value: object) -> datetime | None:
    """A ledger time ('YYYY-MM-DDTHH:MM:SSZ', or ISO with an offset) as an aware instant."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


Stamped = tuple[datetime, Record]


def _on_day(records: Sequence[Record], local: LocalDay) -> tuple[Stamped, ...]:
    """The records stamped on the local date of the clock, oldest first. A record that a
    later catch-up replaces (its id is the catch-up's ``supersedes``) is left out: its
    attempt died before it handed the text over, so only the catch-up counts."""
    replaced = {
        _text(record, "supersedes") for record in records if isinstance(record, Mapping)
    } - {""}
    stamped: list[Stamped] = []
    for record in records:
        if not isinstance(record, Mapping) or _text(record, "id") in replaced:
            continue
        moment = _instant(record.get("ts"))
        if moment is not None and local.date_of(moment) == local.day:
            stamped.append((moment, record))
    stamped.sort(key=lambda pair: pair[0])
    return tuple(stamped)


def _outcomes(deliveries: Iterable[Stamped]) -> dict[str, Record]:
    """The latest ``delivery`` record that names each record id."""
    latest: dict[str, Record] = {}
    for _, record in deliveries:
        refs = record.get("refs") if record.get("kind") == DELIVERY else None
        if isinstance(refs, list):
            for ref in refs:
                if isinstance(ref, str):
                    latest[ref] = record
    return latest


def _status(outcome: Record | None) -> str:
    """The outcome of a delivered record as shown; pending until one is recorded."""
    return OUTCOME_LABELS.get(_text(outcome, "outcome"), PENDING)


def _shown_time(moment: datetime, outcome: Record | None) -> datetime:
    """The delivery time of a delivered record, else the time it was handed over."""
    if _status(outcome) == OUTCOME_LABELS["delivered"]:
        delivered = _instant(outcome.get("delivery_time") if outcome is not None else None)
        if delivered is not None:
            return delivered
    return moment


def _tally(values: Iterable[str]) -> dict[str, int]:
    """How often each value occurs."""
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def _in_order(
    counts: Mapping[str, int], labels: Sequence[tuple[str, str]]
) -> tuple[tuple[str, int], ...]:
    """(label, count) pairs in the order of ``labels``, the zero counts left out."""
    return tuple((label, counts[key]) for key, label in labels if counts.get(key))


def _most_first(counts: Mapping[str, int]) -> tuple[tuple[str, int], ...]:
    """(value, count) pairs, the most frequent first, ties by name (stable output)."""
    return tuple(sorted(counts.items(), key=lambda pair: (-pair[1], pair[0])))


def _names(value: object) -> list[str]:
    """Tool names of a turn record, cleaned."""
    if not isinstance(value, list):
        return []
    return [one_line(name, MAX_LABEL_CHARS) for name in value if isinstance(name, str) and name]


def _route(turn: Record) -> str:
    """local, cloud, or unknown for anything else (SPEC 4.1 route values)."""
    route = _text(turn, "route")
    return route if route in ("local", "cloud") else "unknown"


# --- One window of today's records ----------------------------------------------------


@dataclass(frozen=True)
class _Day:
    """Today's records of both ledgers, oldest first (or the failure of a ledger that could
    not be read), and each record's delivery outcome."""

    activity: tuple[Stamped, ...] | SourceFailure
    deliveries: tuple[Stamped, ...] | SourceFailure
    outcomes: Mapping[str, Record]


@dataclass(frozen=True)
class _Window:
    """What today's records from one time on say (the whole day, or since a recap). A
    ledger that could not be read leaves its counts at zero and is named by its failure;
    the lines show the failure, never the zeros."""

    activity_failure: SourceFailure | None
    deliveries_failure: SourceFailure | None
    requests: tuple[tuple[str, int], ...]
    held: int
    failed: int
    done: tuple[tuple[str, int], ...]
    routes: tuple[tuple[str, int], ...]
    tools: tuple[tuple[str, int], ...]
    drafts_saved: int
    approvals_requested: int
    polls: int
    briefings: tuple[str, ...]
    alerts: tuple[QuotedRow, ...]
    alerts_failed: int
    new_events: tuple[QuotedRow, ...]

    @property
    def request_total(self) -> int:
        return sum(count for _, count in self.requests)


def _of_kind(records: Iterable[Stamped], kind: str) -> list[Stamped]:
    """The records of one ledger kind."""
    return [(moment, record) for moment, record in records if record.get("kind") == kind]


def _briefing_entries(
    deliveries: Sequence[Stamped], runs: Sequence[Stamped], day: _Day, local: LocalDay
) -> tuple[str, ...]:
    """'HH:MM scheduled (delivered)' per briefing handed over, plus a briefing run that
    ended in an error without handing anything over (T-PRO-02: briefing time and trigger)."""
    entries: list[tuple[datetime, str]] = []
    handed_over: set[str] = set()
    for moment, record in _of_kind(deliveries, BRIEFING):
        handed_over.add(_text(record, "execution_id"))
        outcome = day.outcomes.get(_text(record, "id"))
        trigger = TRIGGER_LABELS.get(_text(record, "trigger"), "unknown trigger")
        catch_up = ", catch-up" if record.get("catch_up") is True else ""
        at = _shown_time(moment, outcome)
        entries.append((at, f"{local.clock(at)} {trigger}{catch_up} ({_status(outcome)})"))
    for moment, record in runs:
        failed_run = _text(record, "job") == BRIEFING_JOB and _text(record, "outcome") == "error"
        if failed_run and _text(record, "execution_id") not in handed_over:
            trigger = TRIGGER_LABELS.get(_text(record, "trigger"), "unknown trigger")
            entries.append((moment, f"{local.clock(moment)} {trigger} (run failed)"))
    entries.sort(key=lambda entry: entry[0])
    return tuple(text for _, text in entries)


def _alert_row(moment: datetime, record: Record, day: _Day, local: LocalDay) -> QuotedRow:
    """'HH:MM "title" (kind)', with the outcome when it is not delivered or pending."""
    outcome = day.outcomes.get(_text(record, "id"))
    status = _status(outcome)
    notable = f", {status}" if status not in (OUTCOME_LABELS["delivered"], PENDING) else ""
    kind = ALERT_KIND_LABELS.get(_text(record, "alert_kind"), "alert")
    title = one_line(_text(record, "title"), MAX_EXTERNAL_CHARS) or "(no title)"
    at = local.clock(_shown_time(moment, outcome))
    return QuotedRow(f"{at} ", title, f" ({kind}{notable})", is_suspicious(title))


def _new_event_row(record: Record, local: LocalDay) -> QuotedRow:
    """'"title" (YYYY-MM-DD HH:MM)', the local start of the event that was detected; an
    event that began on an earlier day (one already under way when the watcher first saw
    it) reads '(started yesterday HH:MM)', so no past date is shown (T-PRO-11)."""
    when = _instant(record.get("when"))
    after = ""
    if when is not None:
        start = when.astimezone(local.tz)
        if start.date() < local.day:
            after = f" (started {earlier_point(start, local.day)})"
        else:
            after = f" ({start:%Y-%m-%d %H:%M})"
    title = one_line(_text(record, "title"), MAX_EXTERNAL_CHARS) or "(no title)"
    return QuotedRow("", title, after, is_suspicious(title))


def _from(records: tuple[Stamped, ...] | SourceFailure, since: datetime | None) -> list[Stamped]:
    """The records at or after ``since`` (all when None); none from a failed ledger."""
    if isinstance(records, SourceFailure):
        return []
    return [pair for pair in records if since is None or pair[0] >= since]


def _failure(records: tuple[Stamped, ...] | SourceFailure) -> SourceFailure | None:
    return records if isinstance(records, SourceFailure) else None


def _window(day: _Day, local: LocalDay, since: datetime | None) -> _Window:
    """Counts of the records at or after ``since`` (all of today when None)."""
    activity = _from(day.activity, since)
    deliveries = _from(day.deliveries, since)
    user_channels = {key for key, _ in CHANNEL_LABELS}
    turns = [r for _, r in _of_kind(activity, TURN) if _text(r, "channel") in user_channels]
    outcomes = _tally(_text(turn, "outcome") for turn in turns)
    runs = _of_kind(activity, JOB_RUN)
    alerts = _of_kind(deliveries, ALERT)
    return _Window(
        activity_failure=_failure(day.activity),
        deliveries_failure=_failure(day.deliveries),
        requests=_in_order(_tally(_text(turn, "channel") for turn in turns), CHANNEL_LABELS),
        held=outcomes.get("held", 0),
        failed=outcomes.get("error", 0),
        done=_most_first(
            _tally(
                one_line(_text(turn, "label"), MAX_LABEL_CHARS) or "other"
                for turn in turns
                if _text(turn, "outcome") == "ok"
            )
        ),
        routes=_in_order(_tally(_route(turn) for turn in turns), ROUTE_LABELS),
        tools=_most_first(_tally(name for turn in turns for name in _names(turn.get("tools")))),
        drafts_saved=len(_of_kind(activity, DRAFT_CREATED)),
        approvals_requested=len(_of_kind(activity, APPROVAL_REQUESTED)),
        polls=sum(1 for _, run in runs if _text(run, "job") == WATCHER_JOB),
        briefings=_briefing_entries(deliveries, runs, day, local),
        alerts=tuple(_alert_row(moment, record, day, local) for moment, record in alerts),
        alerts_failed=sum(
            1
            for _, record in alerts
            if _status(day.outcomes.get(_text(record, "id"))) == OUTCOME_LABELS["failed"]
        ),
        new_events=tuple(_new_event_row(r, local) for _, r in _of_kind(deliveries, NEW_EVENT)),
    )


# --- Tomorrow, drafts and approvals ---------------------------------------------------


@dataclass(frozen=True)
class _Tomorrow:
    """Tomorrow's events as listed (early ones, or the first one; all-day ones), with the
    number of events, the first start and how many start before the early cutoff."""

    rows: tuple[QuotedRow, ...]
    total: int
    first_start: datetime | None
    early: int


def _prepare_tomorrow(events: Sequence[Event], local: LocalDay, config: RecapConfig) -> _Tomorrow:
    """The first event and every event before the early cutoff (T-PRO-02, PRO-18)."""
    day = local.day + timedelta(days=1)
    start, end = local.midnight(1), local.midnight(2)
    timed = sorted(
        (e for e in events if not e.all_day and start <= e.start < end),
        key=lambda e: (e.start, e.end, e.title, e.event_id),
    )
    all_day = sorted(
        (e for e in events if e.all_day and e.start < end and start < e.end),
        key=lambda e: (e.title, e.event_id),
    )
    cutoff = local.instant(config.early_cutoff, 1)
    early = [event for event in timed if event.start < cutoff]
    note = f" (before {config.early_cutoff:%H:%M})"
    rows = [event_row(event, day, local.tz, note) for event in early]
    if timed and not early:
        rows.append(event_row(timed[0], day, local.tz, " (first event)"))
    rows.extend(event_row(event, day, local.tz) for event in all_day)
    return _Tomorrow(
        rows=tuple(rows),
        total=len(timed) + len(all_day),
        first_start=timed[0].start if timed else None,
        early=len(early),
    )


def _draft_rank(draft: MailItem) -> tuple[float, str]:
    """The newest draft first (a time without a zone is UTC; none at all comes last), ties
    by message id, so the drafts listed never depend on the order they were read in."""
    saved = draft.received
    if saved is not None and saved.tzinfo is None:
        saved = saved.replace(tzinfo=UTC)
    return (-saved.timestamp() if saved is not None else 0.0, draft.message_id)


def _draft_rows(drafts: Sequence[MailItem]) -> tuple[QuotedRow, ...]:
    """Each pending draft by its subject, as quoted data, the newest first (PRO-17)."""
    return tuple(
        QuotedRow(
            "",
            one_line(draft.subject, MAX_EXTERNAL_CHARS) or "(no subject)",
            "",
            draft.suspicious or bool(draft.signals) or is_suspicious(draft.subject, draft.snippet),
        )
        for draft in sorted(drafts, key=_draft_rank)
    )


def _approval_count(value: int) -> int:
    """The number of pending send approvals, never below zero."""
    return max(int(value), 0)


def _since(value: datetime | None, local: LocalDay) -> datetime | None:
    """The earlier recap's delivery time when it is today and not after the clock. A value
    that is not a time (a ledger text passed on unparsed) is ignored like a missing one,
    so it cannot take the whole recap down."""
    if not isinstance(value, datetime):
        return None
    since = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return since if local.date_of(since) == local.day and since <= local.now else None


# --- Sections -------------------------------------------------------------------------


@dataclass(frozen=True)
class _Budget:
    """How much of each section the text holds: title width, then item counts."""

    title: int
    labels: int
    tools: int
    alerts: int
    new_events: int
    drafts: int
    events: int
    deadlines: int


_FIRST_BUDGET = _Budget(
    title=40, labels=6, tools=4, alerts=3, new_events=2, drafts=3, events=6, deadlines=4
)
# Shorter titles first, then fewer items, the least needed first; tasks by label,
# tomorrow's events and deadlines keep at least one item.
_STEPS: tuple[Callable[[_Budget], _Budget | None], ...] = (
    lambda b: replace(b, title=30) if b.title > 30 else None,
    lambda b: replace(b, tools=b.tools - 1) if b.tools > 0 else None,
    lambda b: replace(b, new_events=b.new_events - 1) if b.new_events > 0 else None,
    lambda b: replace(b, alerts=b.alerts - 1) if b.alerts > 0 else None,
    lambda b: replace(b, drafts=b.drafts - 1) if b.drafts > 0 else None,
    lambda b: replace(b, labels=b.labels - 1) if b.labels > 1 else None,
    lambda b: replace(b, deadlines=b.deadlines - 1) if b.deadlines > 1 else None,
    lambda b: replace(b, events=b.events - 1) if b.events > 1 else None,
    lambda b: replace(b, title=20) if b.title > 20 else None,
)


def _pairs(counts: Sequence[tuple[str, int]], limit: int | None = None) -> str:
    """'web UI 3, Telegram 2', with '+N more' for the pairs left out."""
    shown = counts if limit is None else counts[: max(limit, 0)]
    text = ", ".join(f"{label} {count}" for label, count in shown)
    hidden = len(counts) - len(shown)
    return f"{text}, +{hidden} more" if hidden else text


def _quoted_list(rows: Sequence[QuotedRow], limit: int, width: int) -> str:
    """Up to ``limit`` rows on one line, with '+N more' for the rest."""
    shown = rows[: max(limit, 0)]
    text = ", ".join(row.render(width) for row in shown)
    hidden = len(rows) - len(shown)
    return f"{text}, +{hidden} more" if hidden else text


def _requests(window: _Window) -> str:
    """User requests with their channels; turns on user channels only (T-PRO-11)."""
    total = window.request_total
    if not total:
        return "no requests from you"
    return f"{plural(total, 'request')} from you ({_pairs(window.requests)})"


def _ledger_failure(failure: SourceFailure, ledger: str) -> str:
    """'not available - the activity ledger could not be read (<reason>)'."""
    return failure_text(failure, ledger, LEDGER_PROBLEM)


def _handled_lines(window: _Window, budget: _Budget) -> list[str]:
    """User requests by channel, tasks done by label, held and failed turns (PRO-16)."""
    if window.activity_failure is not None:
        return [f"Handled today: {_ledger_failure(window.activity_failure, ACTIVITY_LEDGER)}"]
    if window.request_total:
        flags = "".join(
            f", {count} {what}"
            for count, what in ((window.held, "held"), (window.failed, "failed"))
            if count
        )
        lines = [
            f"Handled today: {_requests(window)}{flags}",
            f"Tasks done: {_pairs(window.done, budget.labels) if window.done else 'none'}",
            f"Answered by: {_pairs(window.routes)}",
        ]
        if window.tools and budget.tools:
            lines.append(f"Tools used: {_pairs(window.tools, budget.tools)}")
    else:
        lines = ["Handled today: none - no requests from you"]
    if window.drafts_saved or window.approvals_requested:
        lines.append(
            f"Drafts saved {window.drafts_saved}, "
            f"send approvals requested {window.approvals_requested}"
        )
    return lines


def _polls(polls: int) -> str:
    """How watcher polls are named, the only way they appear: never as requests from the
    user (T-PRO-02, T-PRO-11)."""
    return f"{plural(polls, 'watcher poll')} (not requests from you)"


def _polls_part(window: _Window) -> str:
    """The watcher polls of the window, or that they are unknown (activity ledger failed)."""
    if window.activity_failure is not None:
        return "watcher polls " + _ledger_failure(window.activity_failure, ACTIVITY_LEDGER)
    return _polls(window.polls)


def _briefing_part(briefings: Sequence[str]) -> str:
    """The briefings handed over today with time, trigger and outcome (T-PRO-02)."""
    listed = briefings[:MAX_BRIEFINGS_LISTED]
    if not listed:
        return "no briefing"
    more = len(briefings) - len(listed)
    return "briefing " + ", ".join(listed) + (f", +{more} more" if more else "")


def _proactive_lines(window: _Window, budget: _Budget) -> list[str]:
    """Briefing time and trigger, alerts with time and title, new events, polls."""
    if window.deliveries_failure is not None:
        failure = _ledger_failure(window.deliveries_failure, DELIVERIES_LEDGER)
        return [
            f"Proactive: briefings, alerts and new events {failure}",
            f"Background checks: {_polls_part(window)}",
        ]
    alerts = "no alerts"
    if window.alerts:
        failed = f" ({window.alerts_failed} failed)" if window.alerts_failed else ""
        alerts = plural(len(window.alerts), "alert") + failed
    new = "no new events"
    if window.new_events:
        new = f"{plural(len(window.new_events), 'new event')} detected"
    lines = [f"Proactive: {_briefing_part(window.briefings)}; {alerts}; {new}"]
    if window.alerts and budget.alerts:
        lines.append(f"Alerts: {_quoted_list(window.alerts, budget.alerts, budget.title)}")
    if window.new_events and budget.new_events:
        events = _quoted_list(window.new_events, budget.new_events, budget.title)
        lines.append(f"New events: {events}")
    lines.append(f"Background checks: {_polls_part(window)}")
    return lines


def _awaiting_lines(
    drafts: tuple[QuotedRow, ...] | SourceFailure, approvals: int | SourceFailure, budget: _Budget
) -> list[str]:
    """Pending drafts with up to three subjects, and pending send approvals (PRO-17)."""
    if isinstance(drafts, SourceFailure):
        drafts_part = f"drafts {failure_text(drafts, 'the mail service')}"
    else:
        drafts_part = plural(len(drafts), "pending draft") if drafts else "no pending drafts"
    if isinstance(approvals, SourceFailure):
        # "could not be read", never "did not answer": the list may also be missing because
        # no reader was given, and then nothing was asked (the reason says which).
        failure = failure_text(approvals, "the list of send approvals", LEDGER_PROBLEM)
        approvals_part = f"send approvals {failure}"
    elif approvals:
        approvals_part = f"{plural(approvals, 'send approval')} pending"
    else:
        approvals_part = "no send approvals pending"
    nothing = not isinstance(drafts, SourceFailure) and not drafts and approvals == 0
    lines = [f"Awaiting you: {'none - ' if nothing else ''}{drafts_part}, {approvals_part}"]
    if not isinstance(drafts, SourceFailure) and drafts and budget.drafts:
        lines.append(f"Drafts: {_quoted_list(drafts, budget.drafts, budget.title)}")
    return lines


def _deadline_lines(
    items: tuple[DueItem, ...] | SourceFailure | None, config: RecapConfig, budget: _Budget
) -> list[str]:
    """Deadlines that are overdue or due within ``deadline_days`` days (PRO-18)."""
    if items is None:
        return []
    if isinstance(items, SourceFailure):
        return [f"Deadlines: {failure_text(items, 'the deadline radar')}"]
    if not items:
        return [f"Deadlines due within {plural(config.deadline_days, 'day')}: none"]
    shown = items[: budget.deadlines]
    return [
        *(f"Deadline {item.row.render(budget.title)}" for item in shown),
        *more_line(len(items), len(shown), "deadline"),
    ]


def _tomorrow_lines(
    data: _Tomorrow | SourceFailure,
    deadlines: tuple[DueItem, ...] | SourceFailure | None,
    local: LocalDay,
    config: RecapConfig,
    budget: _Budget,
) -> list[str]:
    """Tomorrow's first event and every early one, then the deadlines (T-PRO-02, PRO-18)."""
    label = f"Tomorrow, {long_date(local.day + timedelta(days=1))}"
    if isinstance(data, SourceFailure):
        lines = [f"{label}: calendar {failure_text(data, 'the calendar service')}"]
    elif not data.total:
        lines = [f"{label}: no events"]
    else:
        first = f", first at {local.clock(data.first_start)}" if data.first_start else ""
        cutoff = f"{config.early_cutoff:%H:%M}"
        early = f"{data.early} before {cutoff}" if data.early else f"none before {cutoff}"
        shown = data.rows[: budget.events]
        lines = [
            f"{label}: {plural(data.total, 'event')}{first}, {early}",
            *(row.render(budget.title) for row in shown),
            *more_line(len(data.rows), len(shown), "event"),
        ]
    return lines + _deadline_lines(deadlines, config, budget)


def _since_lines(since: datetime, window: _Window, local: LocalDay) -> list[str]:
    """The same counts for the time after an earlier recap today. A ledger that could not
    be read is named in the sections above; here its counts read "not available"."""
    requests = "requests not available" if window.activity_failure else _requests(window)
    delivered = (
        "alerts and new events not available"
        if window.deliveries_failure
        else f"{plural(len(window.alerts), 'alert')}, {plural(len(window.new_events), 'new event')}"
    )
    polls = "watcher polls not available" if window.activity_failure else _polls(window.polls)
    return [
        f"Since the last recap at {local.clock(since)}: {requests}, {delivered}; "
        f"background checks: {polls}"
    ]


@dataclass(frozen=True)
class _Plan:
    """The recap's data, prepared once; every budget renders from it."""

    today: _Window
    since: tuple[datetime, _Window] | None
    tomorrow: _Tomorrow | SourceFailure
    deadlines: tuple[DueItem, ...] | SourceFailure | None
    drafts: tuple[QuotedRow, ...] | SourceFailure
    approvals: int | SourceFailure


def _plan(inputs: RecapInputs, local: LocalDay, config: RecapConfig) -> _Plan:
    """Prepare each part on its own; a part that fails stays a failure of that part (a
    ledger that is not a list of records reads as unusable data, not as an empty day)."""
    activity = guarded("activity", inputs.activity, lambda records: _on_day(records, local))
    deliveries = guarded("deliveries", inputs.deliveries, lambda records: _on_day(records, local))
    outcomes = {} if isinstance(deliveries, SourceFailure) else _outcomes(deliveries)
    day = _Day(activity, deliveries, outcomes)
    since = _since(inputs.since_last_recap, local)
    deadlines: tuple[DueItem, ...] | SourceFailure | None = None
    if inputs.deadlines is not None:
        deadlines = guarded(
            "deadlines",
            inputs.deadlines,
            lambda items: due_items(items, local, config.deadline_days),
        )
    return _Plan(
        today=_window(day, local, None),
        since=None if since is None else (since, _window(day, local, since)),
        tomorrow=guarded(
            "calendar",
            inputs.tomorrow_events,
            lambda events: _prepare_tomorrow(events, local, config),
        ),
        deadlines=deadlines,
        drafts=guarded("drafts", inputs.drafts, _draft_rows),
        approvals=guarded("approvals", inputs.pending_approvals, _approval_count),
    )


def _sections(
    plan: _Plan, local: LocalDay, config: RecapConfig, budget: _Budget
) -> list[list[str]]:
    """The sections in order; at most five, so at most five bullets (profile rule)."""
    sections = [
        _handled_lines(plan.today, budget),
        _proactive_lines(plan.today, budget),
        _awaiting_lines(plan.drafts, plan.approvals, budget),
        _tomorrow_lines(plan.tomorrow, plan.deadlines, local, config, budget),
    ]
    if plan.since is not None:
        sections.append(_since_lines(*plan.since, local))
    return sections


def render_recap(
    inputs: RecapInputs,
    now: datetime,
    config: RecapConfig,
    *,
    limit: int = RECAP_MAX_CHARS,
) -> str:
    """The recap text for the local day of ``now`` (T-PRO-02, T-PRO-11).

    At most ``limit`` characters (``RECAP_MAX_CHARS`` unless a caller that adds a prefix
    asks for less, see ``briefing.text_limit``) and at most five top-level bullets. Never
    raises: an unexpected error gives a short text that names the failure.
    """
    try:
        bound = text_limit(limit, RECAP_MAX_CHARS)
        local = LocalDay.of(now, config.tz)
        plan = _plan(inputs, local, config)
        header = f"Recap for {long_date(local.day)} ({config.tz.key})"
        texts = (
            assemble(header, _sections(plan, local, config, budget))
            for budget in budgets(_FIRST_BUDGET, _STEPS)
        )
        return fit_text(texts, bound)
    except Exception as exc:
        return unavailable_text("The recap", exc)
